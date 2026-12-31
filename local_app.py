"""仅在本机运行 streamlit run local_app.py --server.address=127.0.0.1。"""
from app import main

if __name__ == "__main__":
    main(local=True)
