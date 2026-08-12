"""
Sobe o app com o waitress em vez do servidor de desenvolvimento do Flask.

gunicorn (usado no Render) não roda no Windows — waitress é o equivalente
para servidor Windows. Uso no servidor do cliente:

    python serve_producao.py

Fica escutando em todas as interfaces de rede (0.0.0.0), então qualquer TV
na mesma rede acessa via http://<IP deste servidor>:5000/
"""
import os

from waitress import serve

from app import app

if __name__ == "__main__":
    porta = int(os.environ.get("PORT", 5000))
    print(f"Servindo em http://0.0.0.0:{porta}/ (Ctrl+C para parar)")
    serve(app, host="0.0.0.0", port=porta)
