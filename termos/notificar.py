# -*- coding: utf-8 -*-
"""Notificação plugável. O fluxo só chama `enviar(texto)`; quem decide COMO é a variável NOTIFY_PROVIDER.

  console     (padrão) só imprime no terminal/log. Útil para começar e para testes.
  evolution   Evolution API (WhatsApp):  EVOLUTION_URL, EVOLUTION_API_KEY, EVOLUTION_INSTANCE
  zapi        Z-API (WhatsApp):          ZAPI_INSTANCE_ID, ZAPI_TOKEN, [ZAPI_CLIENT_TOKEN]
  meta_cloud  WhatsApp Cloud API oficial: WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_TOKEN
              (atenção: texto livre só chega a quem falou com o número nas últimas 24h;
               fora disso a Meta exige template aprovado)
  telegram    TELEGRAM_BOT_TOKEN (NOTIFY_TO = chat_id)
  webhook     POST JSON {"to": "...", "text": "..."} em NOTIFY_WEBHOOK_URL (n8n, Make, Zapier, API própria);
              opcional NOTIFY_WEBHOOK_TOKEN vira "Authorization: Bearer ..."

NOTIFY_TO: um ou mais destinos separados por vírgula (telefone com DDI+DDD só dígitos, ou id do grupo).
Falha ao notificar NUNCA derruba o fluxo: só imprime um aviso.
Para usar outro provedor, basta acrescentar uma função `_xxx(destino, texto)` e registrá-la em PROVEDORES.
"""
import os

import requests

TIMEOUT = 30


def _console(destino, texto):
    print(f"[notificação -> {destino or 'console'}]\n{texto}\n")


def _evolution(destino, texto):
    url = os.environ["EVOLUTION_URL"].rstrip("/")
    inst = os.environ["EVOLUTION_INSTANCE"]
    r = requests.post(f"{url}/message/sendText/{inst}",
                      headers={"apikey": os.environ["EVOLUTION_API_KEY"]},
                      json={"number": destino, "text": texto}, timeout=TIMEOUT)
    r.raise_for_status()


def _zapi(destino, texto):
    base = f"https://api.z-api.io/instances/{os.environ['ZAPI_INSTANCE_ID']}/token/{os.environ['ZAPI_TOKEN']}"
    headers = {}
    if os.getenv("ZAPI_CLIENT_TOKEN"):
        headers["Client-Token"] = os.environ["ZAPI_CLIENT_TOKEN"]
    r = requests.post(f"{base}/send-text", headers=headers,
                      json={"phone": destino, "message": texto}, timeout=TIMEOUT)
    r.raise_for_status()


def _meta_cloud(destino, texto):
    r = requests.post(f"https://graph.facebook.com/v21.0/{os.environ['WHATSAPP_PHONE_NUMBER_ID']}/messages",
                      headers={"Authorization": f"Bearer {os.environ['WHATSAPP_TOKEN']}"},
                      json={"messaging_product": "whatsapp", "to": destino, "type": "text",
                            "text": {"body": texto}}, timeout=TIMEOUT)
    r.raise_for_status()


def _telegram(destino, texto):
    r = requests.post(f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage",
                      json={"chat_id": destino, "text": texto}, timeout=TIMEOUT)
    r.raise_for_status()


def _webhook(destino, texto):
    headers = {}
    if os.getenv("NOTIFY_WEBHOOK_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['NOTIFY_WEBHOOK_TOKEN']}"
    r = requests.post(os.environ["NOTIFY_WEBHOOK_URL"], headers=headers,
                      json={"to": destino, "text": texto}, timeout=TIMEOUT)
    r.raise_for_status()


PROVEDORES = {
    "console": _console, "evolution": _evolution, "zapi": _zapi,
    "meta_cloud": _meta_cloud, "telegram": _telegram, "webhook": _webhook,
}


def enviar(texto):
    """Envia para todos os destinos de NOTIFY_TO. Devolve True se pelo menos um envio deu certo."""
    provedor = os.getenv("NOTIFY_PROVIDER", "console").lower()
    func = PROVEDORES.get(provedor)
    if not func:
        print(f"⚠️  NOTIFY_PROVIDER desconhecido: {provedor} (opções: {', '.join(PROVEDORES)})")
        return False
    destinos = [d.strip() for d in os.getenv("NOTIFY_TO", "").split(",") if d.strip()] or [""]
    algum_ok = False
    for d in destinos:
        try:
            func(d, texto)
            algum_ok = True
        except Exception as e:  # noqa: BLE001 - notificação nunca derruba o fluxo
            print(f"⚠️  Falha ao notificar ({provedor}) {d or '-'}: {e}")
    return algum_ok
