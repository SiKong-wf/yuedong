import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.rag import rag_service

if __name__ == "__main__":
    count = rag_service.ingest(force=True)
    print(f"ingested {count} chunks")
