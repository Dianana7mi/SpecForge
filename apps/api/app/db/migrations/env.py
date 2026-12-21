from alembic import context

from app.config import settings
from app.db.models import Base
from app.db.session import engine

if context.is_offline_mode():
    context.configure(
        url=settings().database_url.get_secret_value(), target_metadata=Base.metadata, literal_binds=True
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    with engine().connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata, compare_server_default=True)
        with context.begin_transaction():
            context.run_migrations()
