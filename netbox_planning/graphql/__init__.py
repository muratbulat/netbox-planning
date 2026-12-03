"""GraphQL API (read-only). NetBox loads ``schema`` from here (PluginConfig default ``graphql.schema``)."""

from .schema import schema

__all__ = ("schema",)
