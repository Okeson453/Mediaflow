from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase,sessionmaker
from .config import get_settings
engine=create_engine(get_settings().database_url,pool_pre_ping=True,pool_size=5,max_overflow=5,connect_args={"options": "-c lock_timeout=5000 -c statement_timeout=60000"} if get_settings().database_url.startswith("postgresql") else {})
SessionLocal=sessionmaker(bind=engine,autoflush=False,expire_on_commit=False)
class Base(DeclarativeBase): pass
def get_db():
    db=SessionLocal()
    try: yield db
    finally: db.close()
