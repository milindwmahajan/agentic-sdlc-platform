-- Local simulation credentials only; isolated from all existing databases.
CREATE ROLE sdlc_app LOGIN PASSWORD 'local-simulation-only';
CREATE DATABASE sdlc OWNER sdlc_app;
CREATE ROLE temporal_service LOGIN PASSWORD 'local-temporal-only' CREATEDB;
CREATE DATABASE temporal OWNER temporal_service;
CREATE DATABASE temporal_visibility OWNER temporal_service;
\connect sdlc
CREATE EXTENSION IF NOT EXISTS vector;
