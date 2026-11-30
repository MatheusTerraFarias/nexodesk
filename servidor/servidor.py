"""
NexoDesk - Servidor intermediário (relay)

Conecta o agente (PC de casa) ao visualizador (navegador do trabalho).
Os dois lados se conectam PARA o servidor, então não é preciso abrir
portas no roteador de casa.

Variáveis de ambiente:
  NEXODESK_SENHA  -> senha de acesso (obrigatória, mínimo 8 caracteres)
  PORT             -> porta HTTP (padrão 8080; o Render define sozinho)
"""
import asyncio
import hmac
import json
import logging
import os
import time
from pathlib import Path

from aiohttp import WSMsgType, web

SENHA = os.environ.get("NEXODESK_SENHA", "")
PORTA = int(os.environ.get("PORT", "8080"))
PASTA_STATIC = Path(__file__).parent / "static"

MAX_FALHAS = 5          # tentativas erradas antes do bloqueio
BLOQUEIO_SEG = 15 * 60  # 15 minutos bloqueado

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("nexodesk")

estado = {"agente": None, "viewer": None}
falhas: dict[str, tuple[int, float]] = {}


def ip_do_cliente(request: web.Request) -> str:
    fwd = request.headers.get("X-Forwarded-For", "")
    return fwd.split(",")[0].strip() if fwd else (request.remote or "?")


def bloqueado(ip: str) -> bool:
    qtd, ate = falhas.get(ip, (0, 0))
    return qtd >= MAX_FALHAS and time.time() < ate


def registrar_falha(ip: str) -> None:
    qtd, ate = falhas.get(ip, (0, 0))
    if time.time() > ate:
        qtd = 0
    falhas[ip] = (qtd + 1, time.time() + BLOQUEIO_SEG)


async def autenticar(ws: web.WebSocketResponse, ip: str) -> bool:
    """A primeira mensagem tem que ser {"senha": "..."}."""
    if bloqueado(ip):
        await ws.send_json({"tipo": "erro", "msg": "Muitas tentativas. Aguarde 15 minutos."})
        return False
    try:
        msg = await ws.receive(timeout=10)
        dados = json.loads(msg.data) if msg.type == WSMsgType.TEXT else {}
    except Exception:
        dados = {}
    senha = str(dados.get("senha", ""))
    if SENHA and hmac.compare_digest(senha.encode(), SENHA.encode()):
        falhas.pop(ip, None)
        return True
    registrar_falha(ip)
    log.warning("Senha incorreta vinda de %s", ip)
    await asyncio.sleep(1)  # atrasa quem tenta adivinhar
    await ws.send_json({"tipo": "erro", "msg": "Senha incorreta."})
    return False


async def enviar(ws, dado) -> None:
    if ws is None or ws.closed:
        return
    try:
        if isinstance(dado, bytes):
            await ws.send_bytes(dado)
        elif isinstance(dado, str):
            await ws.send_str(dado)
        else:
            await ws.send_json(dado)
    except Exception:
        pass


async def ws_agente(request: web.Request):
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=20 * 1024 * 1024)
    await ws.prepare(request)
    ip = ip_do_cliente(request)
    if not await autenticar(ws, ip):
        await ws.close()
        return ws

    antigo = estado["agente"]
    if antigo is not None and not antigo.closed:
        await antigo.close()
    estado["agente"] = ws
    log.info("Agente conectado (%s)", ip)
    await ws.send_json({"tipo": "ok"})
    await enviar(estado["viewer"], {"tipo": "agente_on"})
    if estado["viewer"] is not None and not estado["viewer"].closed:
        await ws.send_json({"tipo": "viewer_on"})

    try:
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                await enviar(estado["viewer"], msg.data)
            elif msg.type == WSMsgType.TEXT:
                await enviar(estado["viewer"], msg.data)
    finally:
        if estado["agente"] is ws:
            estado["agente"] = None
            await enviar(estado["viewer"], {"tipo": "agente_off"})
        log.info("Agente desconectado")
    return ws


async def ws_viewer(request: web.Request):
    ws = web.WebSocketResponse(heartbeat=20)
    await ws.prepare(request)
    ip = ip_do_cliente(request)
    if not await autenticar(ws, ip):
        await ws.close()
        return ws

    antigo = estado["viewer"]
    if antigo is not None and not antigo.closed:
        await enviar(antigo, {"tipo": "erro", "msg": "Outra sessão assumiu o acesso."})
        await antigo.close()
    estado["viewer"] = ws
    log.info("Visualizador conectado (%s)", ip)
    online = estado["agente"] is not None and not estado["agente"].closed
    await ws.send_json({"tipo": "ok", "agente": online})
    await enviar(estado["agente"], {"tipo": "viewer_on"})

    try:
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                await enviar(estado["agente"], msg.data)
    finally:
        if estado["viewer"] is ws:
            estado["viewer"] = None
            await enviar(estado["agente"], {"tipo": "viewer_off"})
        log.info("Visualizador desconectado")
    return ws


async def index(_request):
    return web.FileResponse(PASTA_STATIC / "index.html")


async def saude(_request):
    return web.json_response({"ok": True, "agente_online": estado["agente"] is not None})


def criar_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_get("/saude", saude)
    app.router.add_get("/ws/agente", ws_agente)
    app.router.add_get("/ws/viewer", ws_viewer)
    return app


if __name__ == "__main__":
    if len(SENHA) < 8:
        raise SystemExit("Defina NEXODESK_SENHA com pelo menos 8 caracteres.")
    web.run_app(criar_app(), port=PORTA)
