-- Roles and databases of the hosted test stack (synthetic passwords, tests only).
--
-- buildmetric: owned by buildmetric_owner, who runs `buildmetric storage init` (tables, triggers);
-- the app signs in as buildmetric_app, which may only read and write rows (M10d's two roles).
--
-- buildmetric_single: one role that owns its database and runs the app too, as on a managed
-- PostgreSQL with a single account (the triggers still refuse what the rules forbid).

CREATE ROLE buildmetric_owner LOGIN PASSWORD 'synthetic-owner-password';
CREATE ROLE buildmetric_app LOGIN PASSWORD 'synthetic-app-password';
CREATE DATABASE buildmetric OWNER buildmetric_owner;
REVOKE ALL ON DATABASE buildmetric FROM PUBLIC;
GRANT CONNECT ON DATABASE buildmetric TO buildmetric_app;

CREATE ROLE buildmetric_single LOGIN PASSWORD 'synthetic-single-password';
CREATE DATABASE buildmetric_single OWNER buildmetric_single;
REVOKE ALL ON DATABASE buildmetric_single FROM PUBLIC;

-- Since PostgreSQL 15 only a database's owner may create in its public schema; the test stores
-- each get a schema of their own, created by the owner role.
\connect buildmetric
REVOKE ALL ON SCHEMA public FROM PUBLIC;
\connect buildmetric_single
REVOKE ALL ON SCHEMA public FROM PUBLIC;
