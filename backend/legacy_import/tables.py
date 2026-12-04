"""Static map of legacy PrivAI tables used by migration tooling.

Identifiers are constants so no table name is ever derived from user input.
Shared by ``inventory_legacy`` and ``migrate_legacy``.
"""

LEGACY_TABLES = {
    'users': 'auth_app_userprofile',
    'workspaces': 'workspaces',
    'memberships': 'workspace_memberships',
    'invitations': 'workspace_invitations',
    'oidc_identities': 'oidc_identities',
    'documents': 'documents',
    'document_texts': 'document_texts',
    'revision_work': 'document_app_revisionwork',
    'search_passages': 'document_app_searchpassage',
    'chat_history': 'chat_history',
    'global_questions': 'feedback_app_globalquestion',
    'quality_reports': 'feedback_app_qualityreport',
}

# Tables that must exist before an inventory or import can run.
REQUIRED_TABLES = ('users', 'workspaces', 'memberships', 'documents')

# Tables an import reads, in dependency order.
IMPORT_TABLES = (
    'users',
    'workspaces',
    'memberships',
    'documents',
    'document_texts',
    'chat_history',
    'global_questions',
    'quality_reports',
)
