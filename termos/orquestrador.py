# -*- coding: utf-8 -*-
"""
Máquina de estados do fluxo diário. Rode `python -m termos tick` por cron a cada 15 min; cada execução decide
sozinha o próximo passo olhando os arquivos de estado em ESTADO_DIR:

  mapping_{data}.json             Typebot 1 (decisões) já gerado
  respostas_{data}.json           Typebot 1 respondido e lido
  confirmacao_mapping_{data}.json Typebot 2 (confirmação) gerado
  aplicado_{data}.json            fluxo do dia encerrado (aplicado, cancelado ou sem ações)

O dia analisado é sempre o dia anterior.
"""
import json

from . import aplicar, config, estado, notificar
from . import typebot_flow as tf


def _existe(modelo, data):
    return config.caminho_estado(modelo, data).exists()


def _ler(modelo, data):
    return json.loads(config.caminho_estado(modelo, data).read_text(encoding="utf-8"))


def _gravar(modelo, data, obj):
    config.caminho_estado(modelo, data).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def _marcar_aplicado(data, status, detalhe=""):
    _gravar(config.APLICADO_TPL, data, {"status": status, "detalhe": detalhe,
                                        "em": config.agora().strftime("%Y-%m-%d %H:%M")})


def tick(data=None):
    data = data or config.data_alvo()
    agora = config.agora()
    agora_min = agora.hour * 60 + agora.minute

    if _existe(config.APLICADO_TPL, data):
        print(f"[{data}] fluxo do dia já concluído ({_ler(config.APLICADO_TPL, data)['status']}).")
        return

    if _existe(config.CONFIRMACAO_TPL, data):
        ciclo = _ler(config.CONFIRMACAO_TPL, data).get("ciclo", 1)
        resp = tf.ler_confirmacao(data)
        if resp["tipo"] == "confirmar":
            print(f"[{data}] confirmação recebida - aplicando ajustes...")
            linhas = _ler(config.RESPOSTAS_TPL, data)
            erros = aplicar.aplicar_linhas(linhas, data=data)
            sim = " (SIMULAÇÃO, DRY_RUN)" if config.DRY_RUN else ""
            if erros:
                _marcar_aplicado(data, "aplicado_com_erros", "; ".join(erros))
                texto = (f"⚠️ Ajustes de {data} aplicados{sim}, mas com {len(erros)} erro(s):\n"
                         + "\n".join(f"- {e}" for e in erros))
            else:
                _marcar_aplicado(data, "aplicado")
                texto = f"✅ Ajustes de {data} aplicados com sucesso{sim}! ({len(linhas)} ações)"
            notificar.enviar(texto)
            print(texto)
        elif resp["tipo"] == "cancelar":
            _marcar_aplicado(data, "cancelado")
            print(f"[{data}] cancelado pelo usuário.")
            notificar.enviar(f"❌ Ajustes de {data} cancelados - nada foi aplicado.")
        elif resp["tipo"] == "corrigir":
            print(f"[{data}] correção na linha {resp['linha_idx']} - gerando novo ciclo...")
            linhas = _ler(config.RESPOSTAS_TPL, data)
            if resp["nova_linha"] is None:
                del linhas[resp["linha_idx"]]
            else:
                linhas[resp["linha_idx"]] = resp["nova_linha"]
                linhas.extend(resp["novas_linhas_extra"])
            if resp["novo_tema"]:
                estado.salvar_temas_conteudo([resp["novo_tema"]])
            _gravar(config.RESPOSTAS_TPL, data, linhas)
            if not linhas:
                _marcar_aplicado(data, "sem_acoes")
                notificar.enviar(f"✅ Termos de {data}: após as correções, nada ficou pendente para aplicar.")
            else:
                tf.gerar_confirmacao(data, ciclo=ciclo + 1)
        else:
            print(f"[{data}] aguardando resposta da confirmação...")
        return

    if _existe(config.RESPOSTAS_TPL, data):
        print(f"[{data}] respostas já lidas, gerando confirmação...")
        tf.gerar_confirmacao(data)
        return

    if _existe(config.MAPPING_TPL, data):
        mapping = _ler(config.MAPPING_TPL, data)
        if not tf.esta_completo(mapping["typebot_id"]):
            print(f"[{data}] Typebot de decisões ainda não foi respondido por completo.")
            return
        linhas, temas = tf.montar_linhas(mapping, tf._resultado_mais_recente(mapping["typebot_id"]))
        estado.salvar_temas_conteudo(temas)
        if not linhas:
            _marcar_aplicado(data, "sem_acoes")
            aviso = f"✅ Termos de {data}: nada para positivar/negativar/pausar hoje."
            if temas:
                aviso += f"\n💡 {len(temas)} termo(s) marcado(s) como Tema conteúdo."
            print(aviso)
            notificar.enviar(aviso)
            return
        _gravar(config.RESPOSTAS_TPL, data, linhas)
        print(f"[{data}] respostas lidas ({len(linhas)} ações) - gerando confirmação...")
        tf.gerar_confirmacao(data)
        return

    if agora_min >= config.hora_inicio_min():
        print(f"[{data}] gerando Typebot de decisões...")
        if tf.gerar(data) is None:
            _marcar_aplicado(data, "sem_termos")  # evita reconsultar o Google a cada 15 min
    else:
        print(f"[{data}] ainda não é hora de gerar (antes das {config.HORA_INICIO}).")
