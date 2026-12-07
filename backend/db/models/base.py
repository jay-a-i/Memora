# Initializing one Base class for all SQLAlchemy ORM classes.


from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass
