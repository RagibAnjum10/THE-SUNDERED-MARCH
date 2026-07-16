"""`python -m app.db.init` — create tables and ingest the RAG corpus."""
import asyncio

from app.db.session import create_all
from app.rag.ingest import ingest_corpus


async def main() -> None:
    await create_all()
    n = await ingest_corpus()
    print(f"DB ready; {n} knowledge chunks ingested.")


if __name__ == "__main__":
    asyncio.run(main())
