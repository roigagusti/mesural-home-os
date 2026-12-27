# Autenticació

Mesural Home té **un sol usuari** (el propietari). No hi ha proveïdor extern d'identitat: l'accés es fa amb usuari i contrasenya definits per variables d'entorn.

## Accés al panell

- Credencials: `MESURAL_USERNAME` i `MESURAL_PASSWORD`. A producció són secrets de l'Environment `production` de GitHub. Mai es guarden al codi, fitxers, tests, logs ni commits.
- `POST /api/login` (JSON `{username, password}`) crea una sessió. Requereix la capçalera `X-Requested-With: mesural` (protecció CSRF).
- La cookie `mesural_session` és `HttpOnly`, `Secure`, `SameSite=Lax`, amb caducitat de 30 dies (`MESURAL_SESSION_DAYS`).
- La cookie conté només un identificador de sessió signat amb HMAC-SHA256 (`MESURAL_SESSION_SECRET`). La sessió viu a SQLite (`panel_sessions`), així que el logout i l'expiració la invaliden al servidor.
- La comparació de credencials és de temps constant (digests SHA-256 amb `hmac.compare_digest`).
- Protecció contra força bruta: 5 errors per IP en 15 minuts bloquegen l'intent amb `429`.
- `POST /api/logout` revoca la sessió i esborra la cookie.
- Protegits: tot `/api/*` privat (dispositius, sales, plànol, historial, analítica, configuració, exportació), el plànol estàtic `/floorplan/*` i el panell. Només són públics `/api/health` (sense dades) i `/api/login`, `/api/me`.

Validació de producció: el backend no arrenca si falta `MESURAL_USERNAME`, `MESURAL_PASSWORD`, `MESURAL_SESSION_SECRET` o `MESURAL_PUBLIC_BASE_URL`, si la contrasenya té menys de 12 caràcters o si el secret té menys de 32.

## Autenticació del MCP (OAuth 2.1)

El servidor MCP és un recurs protegit, i el mateix backend fa de servidor d'autorització OAuth 2.1 perquè ChatGPT i Claude puguin connectar-s'hi directament. Es reutilitza la pàgina de login local.

| Endpoint | Funció |
|---|---|
| `/.well-known/oauth-protected-resource` | RFC 9728: `resource`, `authorization_servers`, `scopes_supported` |
| `/.well-known/oauth-authorization-server` | RFC 8414: endpoints, `code_challenge_methods_supported: ["S256"]` |
| `POST /oauth/register` | Registre dinàmic de clients públics (RFC 7591) |
| `GET /oauth/authorize` | Codi d'autorització amb PKCE S256; demana login si cal |
| `POST /oauth/token` | `authorization_code` (PKCE) i `refresh_token` (rotatiu) |
| `POST /oauth/revoke` | Revocació (RFC 7009) |

Regles aplicades:

- Només PKCE S256; `plain` es refusa.
- `redirect_uri` ha de coincidir exactament amb un valor registrat. Hosts permesos: `chatgpt.com`, `claude.ai`, `claude.com`, i loopback (`localhost`, `127.0.0.1`) per a clients locals. Només `https`, excepte loopback. Sense fragment ni credencials. Si l'URI no és vàlid, no es redirigeix mai: es mostra una pàgina d'error.
- `resource` ha de ser `https://<domini>/mcp`; el token queda lligat a aquest recurs (audiència). Un token d'un altre recurs es refusa.
- Scope únic: `read:mesural`. Qualsevol altre scope es refusa.
- Codi d'autorització: 60 segons, d'un sol ús, lligat a client, `redirect_uri` i PKCE. Un codi reutilitzat revoca tots els tokens emesos a partir d'ell.
- Access token: opac, 60 minuts. Refresh token: opac, 30 dies, rotatiu. Reutilitzar un refresh token ja rotat revoca tota la família.
- Tots els tokens i codis es guarden com a SHA-256 a SQLite (`oauth_clients`, `oauth_codes`, `oauth_tokens`). Mai en clar, mai a URLs ni a logs.
- Un token de refresc no serveix com a access token. Un access token als paràmetres de la URL es refusa.
- El MCP respon `401` amb `WWW-Authenticate: Bearer resource_metadata=...` si no hi ha token o és invàlid/caducat/revocat, i `403 insufficient_scope` si el token no té `read:mesural`.

Les claus de dispositiu (`X-Device-Key`) per a la ingesta **no** es veuen afectades per cap d'aquests mecanismes.

## Secrets necessaris a GitHub (Environment `production`)

- Secrets: `MESURAL_USERNAME`, `MESURAL_PASSWORD`, `MESURAL_SESSION_SECRET` (`openssl rand -hex 48`).
- Variable: `MESURAL_PUBLIC_BASE_URL` = `https://mesural.example.com`.

## Què està verificat i què no

Verificat amb tests automàtics: login correcte i erroni, cookies, expiració i invalidació de sessió, CSRF, força bruta, protecció de rutes, PKCE, codis d'un sol ús, rotació i reutilització de refresh tokens, revocació, redirect URIs, audiència i scopes, i un client MCP real del SDK completant el flux OAuth contra el servidor.

**No verificat**: una connexió real des de ChatGPT o Claude. Cap d'aquestes compatibilitats no es dona per bona fins que s'hagi provat una connexió en viu.
