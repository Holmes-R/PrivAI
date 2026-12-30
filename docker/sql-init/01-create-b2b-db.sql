-- Create a separate database for the B2B product.
--
-- The legacy PrivAI app (privai_django.settings) and the B2B product
-- (privai_django.settings_b2b) use different AUTH_USER_MODEL classes. Both
-- write to django_migrations and the auth/admin tables, so they must not
-- share a database. This script only runs when the PostgreSQL data directory
-- is empty (first `docker compose up` with a fresh sql_data volume). Existing
-- volumes are handled non-destructively by `ensure_b2b_database` in the
-- release_b2b service; see docs/b2b-deployment.md.
CREATE DATABASE privai_b2b OWNER privai;
