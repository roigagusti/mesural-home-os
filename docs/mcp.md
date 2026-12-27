# Servidor MCP i connector de ChatGPT

## Endpoint

- URL: `https://mesural.example.com/mcp`
- Transport: Streamable HTTP (stateless, `json_response`)
- Metadades de recurs protegit: `https://mesural.example.com/.well-known/oauth-protected-resource`
- Servidor d'autorització: el mateix domini (`/.well-known/oauth-authorization-server`). Detalls a [auth.md](auth.md).
- Audiència: `https://mesural.example.com/mcp`
- Scope: `read:mesural`
- Clients: registre dinàmic (`/oauth/register`) de clients públics amb PKCE S256.

Cada petició necessita `Authorization: Bearer <access_token>`. Sense token, la resposta és `401` amb `WWW-Authenticate: Bearer resource_metadata=...`. Token invàlid, caducat o revocat: `401 invalid_token`. Token sense `read:mesural`: `403 insufficient_scope`. Els tokens mai van a la URL.

## Eines (només lectura)

`list_devices`, `list_rooms`, `get_current_conditions`, `get_device_readings`, `get_room_conditions`, `get_temperature_history`, `get_humidity_history`, `compare_rooms`, `get_cooling_rate`, `get_dew_point`, `get_condensation_risk`, `get_home_summary`, `get_device_status`.

Cada resposta és JSON amb unitats (°C, %RH), timestamps UTC ISO 8601 i identificadors. Les lectures antigues porten `is_current=false`. El volum és limitat (màxim 500 punts per consulta).

## Connectar ChatGPT

1. ChatGPT → Settings → Connectors → Advanced → activa el mode de desenvolupador, si el teu compte el requereix.
2. Create connector:
   - Name: `Mesural Home`
   - MCP server URL: `https://mesural.example.com/mcp`
   - Authentication: OAuth (ChatGPT s'registra com a client dinàmic; no cal crear cap aplicació externa)
   - Scope: `read:mesural`
3. S'obre la pàgina de login de Mesural Home. Introdueix l'usuari i la contrasenya del propietari i accepta.
4. Prova: «Quina temperatura tenim ara mateix a casa?»

Claude (claude.ai → Connectors → Add custom connector) segueix el mateix flux amb la mateixa URL.

**Estat**: la implementació compleix el flux OAuth 2.1 + PKCE i el MCP amb tests automàtics, però **no s'ha provat una connexió real des de ChatGPT ni des de Claude**. No donar-la per compatible fins fer-ho en viu.

## Preguntes d'exemple

- Quina temperatura tenim ara mateix a casa?
- Quina habitació és la més freda?
- Quin sensor ha deixat d'enviar dades?
- Hi ha risc de condensació al dormitori principal?

## Limitacions

- No s'ha provat la connexió real amb ChatGPT ni Claude (vegeu l'estat anterior).
- No hi ha eines d'escriptura ni de control de dispositius.
