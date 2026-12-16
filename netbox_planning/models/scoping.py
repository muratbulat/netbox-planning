"""
Reverse lookups from NetBox's journal entries and change records to planning objects (SECURITY_AND_PERMISSIONS 1.5).

NetBox restricts ``extras.JournalEntry`` and ``core.ObjectChange`` only by their own ObjectPermissions, whose
constraints can follow a relation but not a generic foreign key. These generic relations give both models a named
reverse lookup (``related_query_name``) to each planning model, so an administrator can write a constraint such as
``{"netbox_planning_task__board__owner__users": "$user"}`` on journal entries or change records. They add no column
and no migration (Django keeps generic relations out of the migration state) and are not exposed by any serializer,
GraphQL type, table or form (all of which list their fields explicitly).
"""

from django.contrib.contenttypes.fields import GenericRelation
from django.db import DEFAULT_DB_ALIAS

__all__ = ("ScopeOnlyGenericRelation", "change_scope", "journal_scope")


class ScopeOnlyGenericRelation(GenericRelation):
    """
    A generic relation used only for lookups. A plain GenericRelation cascades: deleting the planning object would
    delete the related rows. Change records are audit history and must outlive their object, so this relation
    gives Django's deletion collector nothing to delete.
    """

    def bulk_related_objects(self, objs, using=DEFAULT_DB_ALIAS):
        return self.remote_field.model._base_manager.db_manager(using).none()


def journal_scope(query_name):
    """
    NetBox's own ``journal_entries`` relation (JournalingMixin), redefined with a reverse query name. Deleting the
    object deletes its journal entries exactly as before.
    """
    return GenericRelation(
        to="extras.JournalEntry",
        object_id_field="assigned_object_id",
        content_type_field="assigned_object_type",
        related_query_name=query_name,
    )


def change_scope(query_name):
    """A lookup from change records to the changed planning object; never deletes change records."""
    return ScopeOnlyGenericRelation(
        to="core.ObjectChange",
        object_id_field="changed_object_id",
        content_type_field="changed_object_type",
        related_query_name=query_name,
    )
