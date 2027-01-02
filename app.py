import hashlib
import hmac
import io
import logging
import os
import re
import secrets
import time
from functools import wraps
from pathlib import Path

import requests
from dotenv import load_dotenv
from flask import (Flask, jsonify, make_response, redirect, render_template, request, send_file, url_for)
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.middleware.proxy_fix import ProxyFix

from db import (create_airline, delete_airline, delete_flight, get_airline_by_key, get_all_flights, get_board_message_id, get_flight, init_db, list_airlines, set_board_message_id, update_airline, upsert_flight)
from render import render_board

logging.basicConfig( level = logging.INFO, format = "%(asctime)s %(levelname)s %(message)s" )
log = logging.getLogger( "aer" )

load_dotenv( dotenv_path = Path( __file__ ).parent / ".env" )
init_db( )

app = Flask( __name__ )
app.secret_key = os.getenv( "SECRET_KEY", secrets.token_hex( 32 ) )
app.wsgi_app = ProxyFix( app.wsgi_app, x_for = 1, x_proto = 1, x_host = 1 )

limiter = Limiter(
		key_func = get_remote_address,
		app = app,
		default_limits = [ ],
		storage_uri = "memory://",
		)

ADMIN_PASSWORD = os.getenv( "ADMIN_PASSWORD", "admin" )
WEBHOOK_BOARD = os.getenv( "DISCORD_WEBHOOK_BOARD", "" )
WEBHOOK_ALERTS = os.getenv( "DISCORD_WEBHOOK_ALERTS", "" )

log.info( "BOOT ADMIN_PASSWORD=%r SECRET_KEY=%r", ADMIN_PASSWORD, app.secret_key )

GUIDES_DIR = Path( __file__ ).parent / "static" / "guides"

_last_board_edit = 0.0
BOARD_THROTTLE = 2.0

FLIGHT_RE = re.compile( r"^[A-Za-z0-9-]+$" )
COLOR_RE = re.compile( r"^#[0-9A-Fa-f]{6}$" )


def _normalize_url( u ):
	u = (u or "").strip( )
	if not u:
		return ""
	if not re.match( r"^https?://", u, re.IGNORECASE ):
		u = "https://" + u
	return u


@app.errorhandler( 429 )
def ratelimit_handler( e ):
	return jsonify( { "error": "Rate limit exceeded" } ), 429


def api_key_required( f ):
	@wraps( f )
	def wrapper( *a, **kw ):
		key = request.headers.get( "X-API-Key", "" ).strip( )
		if not key:
			return jsonify( { "error": "Missing X-API-Key" } ), 401
		airline = get_airline_by_key( key )
		if not airline:
			return jsonify( { "error": "Invalid API key" } ), 401
		request.airline = airline
		return f( *a, **kw )

	return wrapper


def _admin_token( ):
	return hmac.new(
			app.secret_key.encode( ), ADMIN_PASSWORD.encode( ), hashlib.sha256
			).hexdigest( )


def admin_required( f ):
	@wraps( f )
	def wrapper( *a, **kw ):
		token = request.cookies.get( "admin_token", "" )
		if not hmac.compare_digest( token, _admin_token( ) ):
			return jsonify( { "error": "Unauthorized" } ), 401
		return f( *a, **kw )

	return wrapper


def _send_alert( airline, flight, action ):
	if not WEBHOOK_ALERTS:
		return
	color = airline.get( "color" ) or "#96C2FF"
	try:
		color_int = int( color.lstrip( "#" ), 16 )
	except Exception:
		color_int = 0x96C2FF

	content = ""
	role = (airline.get( "ping_role" ) or "").strip( )
	if role:
		content = f"<@&{role}>"

	flight_number = flight.get( "flight_number", "N/A" )
	status = flight.get( "status", "Scheduled" )
	depar = flight.get( "departure", "?" )
	arriv = flight.get( "arrival", "?" )
	aircraft = flight.get( "aircraft", "—" )
	departure_time_fixed = int( flight.get( "departure_time" ) or 0 ) or None
	arrival_time_fixed = int( flight.get( "arrival_time" ) or 0 ) or None
	airline_name = airline.get( "airline_name", "—" )
	website = _normalize_url( airline.get( "website" ) )
	banner = _normalize_url( airline.get( "banner_url" ) )
	discord = airline.get( "discord", "" )

	embed = {
		"title": f"{flight_number} is {status}",
		"description": f"**{depar} → {arriv}**",
		"color": color_int,
		"fields": [
			{
				"name": "Departure",
				"value": f"<t:{departure_time_fixed}>" if departure_time_fixed else "N/A"
				},
			{
				"name": "Arrival",
				"value": f"<t:{arrival_time_fixed}>" if arrival_time_fixed else "N/A"
				},
			{
				"name": "Aircraft",
				"value": f"{aircraft}"
				},
			{
				"name": "Status",
				"value": f"{status}"
				}
			],
		"author": {
			"name": f"{airline_name}",
			"url": f"{website}" if website else ""
			},
		"image": {
			"url": f"{banner}" if banner else ""
			}
		}
	if discord:
		embed[ "footer" ] = { "text": f"Discord → {discord}" }

	message = {
		"content": content,
		"embeds": [ embed ],
		"attachments": [ ]
		}
	try:
		r = requests.post( WEBHOOK_ALERTS, json = message, timeout = 10 )
		if r.status_code not in (200, 204):
			log.warning( "alert webhook %s: %s", r.status_code, r.text[ :200 ] )
	except Exception as e:
		log.error( "alert webhook error: %s", e )


def _delete_board_message( message_id ):
	if not message_id or not WEBHOOK_BOARD:
		return
	try:
		url = f"{WEBHOOK_BOARD}/messages/{message_id}"
		r = requests.delete( url, timeout = 15 )
		if r.status_code not in (200, 204, 404):
			log.warning( "board delete %s: %s", r.status_code, r.text[ :200 ] )
	except Exception as e:
		log.error( "board delete error: %s", e )


def _update_board( ):
	global _last_board_edit
	if not WEBHOOK_BOARD:
		return
	now = time.time( )
	if now - _last_board_edit < BOARD_THROTTLE:
		return
	_last_board_edit = now

	flights = get_all_flights( )
	png = render_board( flights )

	old_id = get_board_message_id( )
	if old_id:
		_delete_board_message( old_id )
		set_board_message_id( None )

	files = { "file": ("board.png", io.BytesIO( png ), "image/png") }
	payload = { "content": "" }

	try:
		r = requests.post( WEBHOOK_BOARD, data = payload, files = files, timeout = 15 )
		if r.status_code in (200, 201):
			data = r.json( )
			set_board_message_id( data.get( "id" ) )
		else:
			log.warning( "board post %s: %s", r.status_code, r.text[ :200 ] )
	except Exception as e:
		log.error( "board webhook error: %s", e )


@app.route( "/healthz" )
def healthz( ):
	return jsonify( { "ok": True } )


@app.route( "/" )
@app.route( "/home" )
def home( ):
	return render_template( "index.html" )


@app.route( "/howto" )
def howto( ):
	return render_template( "guides.html" )


@app.route( "/api/schedule.png" )
def schedule_png( ):
	png = render_board( get_all_flights( ) )
	return make_response( png, 200, { "Content-Type": "image/png" } )


@app.route( "/api/guides" )
def api_guides( ):
	if not GUIDES_DIR.exists( ):
		return jsonify( [ ] )
	out = [ ]
	for p in sorted( GUIDES_DIR.glob( "*.pdf" ) ):
		size = p.stat( ).st_size
		out.append(
				{
					"name": p.stem,
					"size": f"{size / 1024:.0f} KB",
					"url": f"/static/guides/{p.name}",
					}
				)
	return jsonify( out )


@app.route( "/api/airlines" )
def api_airlines( ):
	return jsonify(
			[
				{
					"airline_id": a[ "airline_id" ], "airline_name": a[ "airline_name" ],
					"website": a[ "website" ], "color": a[ "color" ]
					}
				for a in list_airlines( )
				]
			)


@app.route( "/get/schedule", methods = [ "GET" ] )
def get_schedule( ):
	return jsonify( get_all_flights( ) )


@app.route( "/get/schedule/<flight_identifier>", methods = [ "GET" ] )
def get_schedule_one( flight_identifier ):
	flights = get_all_flights( )
	for f in flights:
		if str( f[ "id" ] ) == str( flight_identifier ) or f[ "flight_number" ] == flight_identifier:
			return jsonify( f )
	return jsonify( { "error": "Flight not found" } ), 404


@app.route( "/create_flight", methods = [ "POST" ] )
@limiter.limit( "2/minute", key_func = lambda: request.headers.get( "X-API-Key", "anon" ) )
@api_key_required
def create_flight( ):
	data = request.get_json( silent = True ) or { }
	airline = request.airline
	fn = str( data.get( "flight_number", "" ) ).replace( " ", "" )
	if not fn or not FLIGHT_RE.match( fn ):
		return jsonify( { "error": "Invalid flight_number" } ), 400

	line_color = data.get( "line_color", "#FFFFFF" )
	if not COLOR_RE.match( line_color ):
		line_color = "#FFFFFF"

	now = int( time.time( ) )
	payload = {
		"flight_number": fn,
		"departure": data.get( "departure", "" ),
		"arrival": data.get( "arrival", "" ),
		"ptfs_departure": data.get( "ptfs_departure", data.get( "departure", "" ) ),
		"ptfs_arrival": data.get( "ptfs_arrival", data.get( "arrival", "" ) ),
		"aircraft": data.get( "aircraft", "" ),
		"status": data.get( "status", "Scheduled" ),
		"route_type": data.get( "route_type", "ptfs" ),
		"departure_time": int( data.get( "departure_time", data.get( "datetime", 0 ) ) or 0 ),
		"arrival_time": int( data.get( "arrival_time", 0 ) or 0 ),
		"line_color": line_color,
		"updated_at": now,
		}
	upsert_flight( airline[ "airline_id" ], payload )
	_send_alert( airline, payload, "Created" )
	_update_board( )
	return jsonify( { "message": "ok", "flight_number": fn } ), 201


@app.route( "/update/<flight_number>", methods = [ "POST" ] )
@limiter.limit( "2/minute", key_func = lambda: request.headers.get( "X-API-Key", "anon" ) )
@api_key_required
def update_flight( flight_number ):
	data = request.get_json( silent = True ) or { }
	airline = request.airline
	fn = flight_number.replace( " ", "" )
	if not FLIGHT_RE.match( fn ):
		return jsonify( { "error": "Invalid flight_number" } ), 400
	existing = get_flight( airline[ "airline_id" ], fn )
	if not existing:
		return jsonify( { "error": "Flight not found" } ), 404

	fields = data.get( "field" ) or [ ]
	new = data.get( "new" ) or [ ]
	mapping = {
		"flight_number": "flight_number",
		"departure": "departure",
		"arrival": "arrival",
		"departure_time": "departure_time",
		"datetime": "departure_time",
		"arrival_time": "arrival_time",
		"status": "status",
		"aircraft": "aircraft",
		"ptfs_departure": "ptfs_departure",
		"ptfs_arrival": "ptfs_arrival",
		"route_type": "route_type",
		"line_color": "line_color",
		}
	payload = { "flight_number": fn, "updated_at": int( time.time( ) ) }
	changed = False
	for f, v in zip( fields, new ):
		if f in mapping:
			key = mapping[ f ]
			if key in ("departure_time", "arrival_time"):
				try:
					val = int( float( v ) )
				except Exception:
					val = existing.get( key ) or 0
			elif key == "line_color":
				val = v if COLOR_RE.match( str( v ) ) else "#FFFFFF"
			else:
				val = v
			if existing.get( key ) != val:
				changed = True
			payload[ key ] = val

	if not changed:
		return jsonify( { "message": "no changes" } ), 200

	upsert_flight( airline[ "airline_id" ], payload )
	_send_alert( airline, { **existing, **payload }, "Updated" )
	_update_board( )
	return jsonify( { "message": "ok" } ), 200


@app.route( "/delete_flight/<flight_number>", methods = [ "DELETE" ] )
@limiter.limit( "2/minute", key_func = lambda: request.headers.get( "X-API-Key", "anon" ) )
@api_key_required
def delete_flight_route( flight_number ):
	airline = request.airline
	fn = flight_number.replace( " ", "" )
	if not FLIGHT_RE.match( fn ):
		return jsonify( { "error": "Invalid flight_number" } ), 400
	existing = get_flight( airline[ "airline_id" ], fn )
	if not existing:
		return jsonify( { "error": "Flight not found" } ), 404
	delete_flight( airline[ "airline_id" ], fn )
	_send_alert( airline, existing, "Deleted" )
	_update_board( )
	return jsonify( { "message": "ok" } ), 200


# ---------------------------------------------------------------------------
# Admin: proxy DB download from a specific airline's site
# ---------------------------------------------------------------------------

@app.route( "/admin/download-db/<int:airline_id>", methods = [ "GET" ] )
@limiter.limit( "10/minute" )
@admin_required
def admin_download_db( airline_id ):
	airlines = { a[ "airline_id" ]: a for a in list_airlines( ) }
	a = airlines.get( airline_id )
	if not a or not a.get( "website" ) or not a.get( "api_key" ):
		return jsonify( { "error": "Airline has no website or API key" } ), 400

	base = _normalize_url( a[ "website" ] ).rstrip( "/" )
	url = f"{base}/api/system/download-db"

	try:
		r = requests.get( url, headers = { "X-API-Key": a[ "api_key" ] }, timeout = 30 )
	except Exception as e:
		log.error( "admin download-db request failed: %s", e )
		return jsonify( { "error": f"Request failed: {e}" } ), 502

	if r.status_code != 200:
		return jsonify(
				{
					"error": f"Remote site returned {r.status_code}",
					"detail": r.text[ :300 ],
					}
				), 502

	host = re.sub( r"^https?://", "", base, flags = re.IGNORECASE )
	host = host.split( "/" )[ 0 ].split( ":" )[ 0 ]
	host = host.lower( )
	if host.startswith( "www." ):
		host = host[ 4: ]
	label = host.split( "." )[ 0 ] or "airline"
	label = re.sub( r"[^a-z0-9_-]", "", label ) or "airline"
	filename = f"{label}.db"

	return send_file(
			io.BytesIO( r.content ),
			as_attachment = True,
			download_name = filename,
			mimetype = "application/octet-stream",
			)


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------

@app.route( "/admin" )
def admin_page( ):
	token = request.cookies.get( "admin_token", "" )
	authed = hmac.compare_digest( token, _admin_token( ) )
	return render_template( "admin.html", authed = authed )


@app.route( "/admin/login", methods = [ "POST" ] )
def admin_login( ):
	pw = (request.form.get( "password" ) or "").strip( )
	if hmac.compare_digest( pw, ADMIN_PASSWORD ):
		resp = make_response( redirect( url_for( "admin_page" ) ) )
		resp.set_cookie( "admin_token", _admin_token( ), httponly = True, samesite = "Strict" )
		return resp
	return redirect( url_for( "admin_page" ) )


@app.route( "/admin/logout", methods = [ "POST" ] )
def admin_logout( ):
	resp = make_response( redirect( url_for( "admin_page" ) ) )
	resp.delete_cookie( "admin_token" )
	return resp


@app.route( "/admin/airlines", methods = [ "GET" ] )
@admin_required
def admin_list_airlines( ):
	return jsonify( list_airlines( ) )


@app.route( "/admin/airlines", methods = [ "POST" ] )
@limiter.limit( "30/minute" )
@admin_required
def admin_create_airline( ):
	data = request.get_json( silent = True ) or { }
	if not data.get( "airline_name" ) or not data.get( "api_key" ):
		return jsonify( { "error": "airline_name and api_key required" } ), 400
	color = data.get( "color", "#96C2FF" )
	if not COLOR_RE.match( color ):
		data[ "color" ] = "#96C2FF"
	data[ "website" ] = _normalize_url( data.get( "website" ) )
	data[ "banner_url" ] = _normalize_url( data.get( "banner_url" ) )
	aid = create_airline( data )
	return jsonify( { "airline_id": aid } ), 201


@app.route( "/admin/airlines/<int:airline_id>", methods = [ "PUT" ] )
@limiter.limit( "30/minute" )
@admin_required
def admin_update_airline( airline_id ):
	data = request.get_json( silent = True ) or { }
	if "color" in data and not COLOR_RE.match( data[ "color" ] ):
		data[ "color" ] = "#96C2FF"
	if "website" in data:
		data[ "website" ] = _normalize_url( data[ "website" ] )
	if "banner_url" in data:
		data[ "banner_url" ] = _normalize_url( data[ "banner_url" ] )
	update_airline( airline_id, data )
	return jsonify( { "message": "ok" } ), 200


@app.route( "/admin/airlines/<int:airline_id>", methods = [ "DELETE" ] )
@limiter.limit( "30/minute" )
@admin_required
def admin_delete_airline( airline_id ):
	delete_airline( airline_id )
	return jsonify( { "message": "ok" } ), 200


if __name__ == "__main__":
	app.run( host = "0.0.0.0", port = 5000, debug = False )
