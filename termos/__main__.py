# -*- coding: utf-8 -*-
"""CLI:  python -m termos <comando> [--data YYYY-MM-DD] [--confirmar]

  tick                      passo automático do dia (use no cron, a cada 15 min)
  gerar      --data D       gera o Typebot de decisões do dia D
  ler        --data D       lê as respostas e monta a tabela de ações
  confirmacao --data D      gera o Typebot de confirmação
  aplicar    --data D [--confirmar]   mostra (ou aplica, com --confirmar) as ações
  testar-notificacao        manda uma mensagem de teste pelo provedor configurado
"""
import sys


def _arg(args, nome):
    try:
        return args[args.index(nome) + 1]
    except (ValueError, IndexError):
        print(f"Faltou {nome} YYYY-MM-DD")
        sys.exit(1)


def main(argv=None):
    for fluxo in (sys.stdout, sys.stderr):  # emojis quebram em consoles Windows (cp1252)
        if hasattr(fluxo, "reconfigure"):
            fluxo.reconfigure(encoding="utf-8", errors="replace")
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return
    cmd = args[0]
    if cmd == "tick":
        from .orquestrador import tick
        tick(args[args.index("--data") + 1] if "--data" in args else None)
    elif cmd == "gerar":
        from .typebot_flow import gerar
        gerar(_arg(args, "--data"))
    elif cmd == "ler":
        from .typebot_flow import ler
        ler(_arg(args, "--data"))
    elif cmd == "confirmacao":
        from .typebot_flow import gerar_confirmacao
        gerar_confirmacao(_arg(args, "--data"))
    elif cmd == "aplicar":
        from .aplicar import main as aplicar_main
        aplicar_main(_arg(args, "--data"), confirmar="--confirmar" in args)
    elif cmd == "testar-notificacao":
        from .notificar import enviar
        print("OK" if enviar("✅ Teste de notificação do fluxo de termos de pesquisa.") else "FALHOU")
    else:
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main()
