#!/usr/bin/env python3
"""Avisos del job diario por Telegram (al mismo chat que atiende el bot).

Todos van de la biblioteca familiar, y distinguen de quién es la culpa:

- caducó STEAM_REFRESH_TOKEN (dura meses): hay que renovarlo en el .env del Mac;
- STEAM_REFRESH_TOKEN falla aunque su fecha diga que vale: Steam la ha rechazado (un
  cierre de sesión la invalida) o ha cambiado algo, como el 8 de diciembre de 2026;
- no hay refresh token y caducó STEAM_WEBAPI_TOKEN (dura ~24 h): lo de siempre;
- el token está bien y Steam falló hoy: no hay nada que hacer.

Sin token de Telegram o sin chat, no hace nada.

    python src/notify.py
"""
import json
import logging
import os
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from config import DATA_DIR, load_env

log = logging.getLogger("notify")
STATUS = DATA_DIR / "raw" / "export_status.json"
DEGRADED = ("Sigo con los juegos y fechas del último export bueno, pero las horas de los juegos "
            "familiares no se actualizan.")
REFRESH_HELP = ("Para renovarla: con la sesión de Steam iniciada en el navegador, abre "
                "login.steampowered.com/jwt/refresh y, en DevTools → Application → Cookies, "
                "elige el origen login.steampowered.com y copia el valor ENTERO de la cookie "
                "«steamRefresh_steam» (con el 7656…%7C%7C de delante) a STEAM_REFRESH_TOKEN en "
                "el .env del Mac; luego ejecuta scripts/daily.sh. La nueva dura meses.")

TOKEN_HELP = ("⚠ Hoy no he podido leer la biblioteca familiar ({error}).\n"
              + DEGRADED + "\n\n"
              "Para renovarlo: con la sesión de Steam iniciada en el navegador, abre "
              "store.steampowered.com y, en DevTools → Application → Cookies, copia el valor "
              "entero de la cookie «steamLoginSecure» a STEAM_WEBAPI_TOKEN en el .env del Mac; "
              "luego ejecuta scripts/daily.sh.\n\n"
              "Para no tener que hacerlo cada día, pon un STEAM_REFRESH_TOKEN (ver README).")
REFRESH_EXPIRED = ("⚠ Caducó el token de la biblioteca familiar ({error}).\n"
                   + DEGRADED + "\n\n" + REFRESH_HELP)
REFRESH_EXPIRED_ON = ("⚠ Caducó STEAM_REFRESH_TOKEN el {expiry} ({error}).\n"
                      + DEGRADED + "\n\n" + REFRESH_HELP)
# La cookie no ha caducado y aun así falla: el 8 de diciembre de 2026 era Steam, que cambió la
# vía web, y el aviso decía «Caducó». Si la revocó un cierre de sesión, sí toca sacar otra.
REJECTED_HELP = ("La cookie de STEAM_REFRESH_TOKEN vale hasta el {expiry}: no ha caducado, así "
                 "que Steam la ha rechazado o ha cambiado algo. Compruébalo en el Mac con "
                 ".venv/bin/python ops/steam_refresh_token.py. Si cerraste sesión en el navegador "
                 "de donde la sacaste, Steam la habrá invalidado y toca sacar otra. " + REFRESH_HELP
                 + " Si con una nueva sigue fallando, es cosa de Steam y hay que tocar el código.")
REFRESH_REJECTED = ("⚠ No he podido renovar el token de la biblioteca familiar ({error}).\n"
                    + DEGRADED + "\n\n" + REJECTED_HELP)
REFRESH_EXPIRED_BUT_OK = ("⚠ Caducó STEAM_REFRESH_TOKEN{on} ({error}), pero hoy he leído la "
                          "biblioteca familiar con el STEAM_WEBAPI_TOKEN manual, que dura ~24 h.\n\n"
                          + REFRESH_HELP)
REFRESH_REJECTED_BUT_OK = ("⚠ No he podido renovar con STEAM_REFRESH_TOKEN ({error}). Hoy he leído "
                           "la biblioteca familiar con el STEAM_WEBAPI_TOKEN manual, que dura ~24 h.\n\n"
                           + REJECTED_HELP)
STEAM_FAILED = ("⚠ Hoy no he podido leer la biblioteca familiar ({error}).\n"
                + DEGRADED + "\n\n"
                "El token está bien, así que no hace falta que toques nada: lo reintento mañana. "
                "Si se repite varios días, Steam habrá cambiado algo.")


def message_for(status: dict, today: str | None = None) -> str | None:
    """El aviso que toca según el estado del export, o None si todo fue bien.

    Si la cookie de refresco falla, su fecha (`refresh_expiry`) dice si caducó de verdad
    o si Steam la rechazó estando vigente; sin fecha, se da por caducada, como antes."""
    today = today or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    refresh_error = status.get("refresh_error") or ""
    expiry = status.get("refresh_expiry") or ""
    valid = bool(expiry) and expiry > today
    if status.get("shared_ok", True):
        # El refresh token ya no vale, pero el manual ha salvado el día: conviene saberlo.
        if not refresh_error:
            return None
        if valid:
            return REFRESH_REJECTED_BUT_OK.format(error=refresh_error, expiry=expiry)
        return REFRESH_EXPIRED_BUT_OK.format(error=refresh_error, on=f" el {expiry}" if expiry else "")
    if refresh_error:
        if valid:
            return REFRESH_REJECTED.format(error=refresh_error, expiry=expiry)
        if expiry:
            return REFRESH_EXPIRED_ON.format(error=refresh_error, expiry=expiry)
        return REFRESH_EXPIRED.format(error=refresh_error)
    if status.get("token_source") == "refresh":
        return STEAM_FAILED.format(error=status.get("shared_error") or "error desconocido")
    return TOKEN_HELP.format(error=status.get("shared_error") or "error desconocido")


def send(text: str, token: str, chat_id: str, post=None) -> bool:
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text,
                                   "link_preview_options": json.dumps({"is_disabled": True})}).encode()
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        if post is not None:
            post(url, data)
        else:
            urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=30).close()
        return True
    except OSError as e:  # la URL lleva el token: no se registra
        log.warning("No se pudo enviar el aviso por Telegram: %s", type(e).__name__)
        return False


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    load_env()
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_ALLOWED_CHAT_ID", "").strip()
    if not (token and chat_id and STATUS.exists()):
        return
    status = json.loads(STATUS.read_text(encoding="utf-8"))
    if status.get("date") != datetime.now(timezone.utc).strftime("%Y-%m-%d"):
        return  # el export de hoy no llegó a escribirlo: no repetir el aviso de otro día
    text = message_for(status)
    if text and send(text, token, chat_id):
        print("✓ aviso enviado por Telegram")


if __name__ == "__main__":
    main()
