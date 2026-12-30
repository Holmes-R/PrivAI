-- Create a separate database for the B2B product.
--
-- The legacy PrivAI app (privai_django.settings) and the B2B product
-- (privai_django.settings_b2b) use different AUTH_USER_MODEL classes. Both
-- write to django_migrations and the auth/admin tables, so they must not
-- share a database. This script only runs when the PostgreSQL data directory
-- is empty (first `docker compose up` with a fresh sql_data volume).
CREATE DATABASE privai_b2b OWNER privai;
