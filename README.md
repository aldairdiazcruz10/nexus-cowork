# Nexus Cowork

Sistema de gestión para Nexus Cowork: inicio de sesión, panel, espacios, reservas y usuarios.

- **Stack:** Flask + SQLAlchemy + PostgreSQL (Neon), desplegado en Render.
- **Variables de entorno:** `DATABASE_URL`, `SECRET_KEY`, `ADMIN_USER`, `ADMIN_EMAIL`, `ADMIN_PASSWORD` (solo se usan para crear el primer administrador), `TZ`.

## Correr en local
```bash
pip install -r requirements.txt
flask --app app run --debug
```
Sin `DATABASE_URL` usa SQLite local. Usuario inicial: `admin` / `admin12345`.
