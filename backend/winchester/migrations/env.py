from alembic import context

from winchester import models  # noqa: F401
from winchester.db import Base, UTCDateTime



def render_item(kind, item, _):
    return "sa.DateTime()" if kind == "type" and isinstance(item, UTCDateTime) else False


def include_object(_, name, kind, reflected, compare_to):
    return not (kind == "table" and name.startswith("memory_fts"))


context.configure(connection=context.config.attributes["connection"], target_metadata=Base.metadata, render_as_batch=True,
                  render_item=render_item, include_object=include_object)
with context.begin_transaction():
    context.run_migrations()
