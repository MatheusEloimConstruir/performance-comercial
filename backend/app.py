import os
from datetime import date
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

from data_source import (
    get_diario,
    get_data_mais_recente,
    get_mensal,
    get_anual,
    get_anos_disponiveis,
)

# O Flask serve a API e os arquivos estáticos do frontend juntos (mesma
# origem) — não precisa de CORS, e em produção é um único serviço/URL.
FRONTEND_DIR = Path(__file__).parent.parent / "frontend"

app = Flask(__name__, static_folder=str(FRONTEND_DIR), static_url_path="")


@app.get("/")
def raiz():
    return send_from_directory(FRONTEND_DIR, "index.html")


@app.get("/api/diario")
def diario():
    data_param = request.args.get("data")
    if data_param:
        data = date.fromisoformat(data_param)
    else:
        data = get_data_mais_recente()
    return jsonify(get_diario(data))


@app.get("/api/mensal")
def mensal():
    ano_param = request.args.get("ano")
    mes_param = request.args.get("mes")
    if ano_param and mes_param:
        ano, mes = int(ano_param), int(mes_param)
    else:
        # Mês do dia mais recente com venda de verdade — não o mês mais
        # recente que só tem meta cadastrada (meta pode já cobrir meses
        # futuros que ainda não aconteceram nas vendas).
        data_recente = get_data_mais_recente()
        ano, mes = data_recente.year, data_recente.month
    return jsonify(get_mensal(ano, mes))


@app.get("/api/anual")
def anual():
    ano_param = request.args.get("ano")
    ano = int(ano_param) if ano_param else get_anos_disponiveis()[-1]
    return jsonify(get_anual(ano))


if __name__ == "__main__":
    # Em produção (Render) quem sobe o app é o gunicorn (ver render.yaml),
    # não este bloco — ele só roda no `python app.py` local.
    app.run(debug=True, port=int(os.environ.get("PORT", 5000)))
