"""Database-level append-only protection for the feed requirement ledger.

The model and queryset already refuse UPDATE and DELETE, but that only guards
code that goes through Django. This trigger refuses them in the database too,
so raw SQL, a shell session or another tool cannot rewrite history. INSERT is
untouched, and TRUNCATE (used by the test runner between cases) does not fire
row triggers. PostgreSQL only; other backends keep the application guard.
"""
from django.db import migrations

CREATE = """
CREATE OR REPLACE FUNCTION broiler_feed_ledger_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'broiler_feedrequirementledger is append-only (% refused)', TG_OP
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS feed_ledger_append_only ON broiler_feedrequirementledger;
CREATE TRIGGER feed_ledger_append_only
    BEFORE UPDATE OR DELETE ON broiler_feedrequirementledger
    FOR EACH ROW EXECUTE FUNCTION broiler_feed_ledger_append_only();
"""
DROP = """
DROP TRIGGER IF EXISTS feed_ledger_append_only ON broiler_feedrequirementledger;
DROP FUNCTION IF EXISTS broiler_feed_ledger_append_only();
"""


def forwards(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(CREATE, params=None)


def backwards(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(DROP, params=None)


class Migration(migrations.Migration):
    dependencies = [("broiler", "0096_feed_ledger_issues_and_constraints")]
    operations = [migrations.RunPython(forwards, backwards)]
