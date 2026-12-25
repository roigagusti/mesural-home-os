# Firmware ESPHome

## Exemple de maquinari ESP32

- ESP32-D0WDQ6 revisió 1.0, flaix de 4 MB, framework ESP-IDF.
- Sensor DHT22 / AM2302 a GPIO4.
- ESPHome 2026.11.3.
- Hostname i IP: els que configureu a la vostra xarxa.
- Wi-Fi, API ESPHome xifrada i OTA xifrada provades a la placa física.

El perfil ESP8266 (NodeMCU, MCP9700) és documentació antiga. Es mantindrà com a perfil de dispositiu separat quan s'incorpori.

Fitxers a `firmware/`:

- `example-node.yaml`: node d’exemple, ESP32 (ESP-IDF), DHT22 a GPIO4.
- `secrets.example.yaml`: plantilla de secrets. Copia-la a `secrets.yaml` (ignorat per git).

## Comportament

- Una sola petició HTTPS `POST /ingest/example-node` per lectura, amb `t` i `h` junts.
- `verify_ssl: true`: valida el certificat del servidor.
- Capçalera `X-Device-Key` amb la clau individual del dispositiu.
- Camps opcionals: `wifi_rssi`, `uptime_seconds`, `firmware_version`, `reading_id` únic per evitar duplicats.
- Reintents limitats: 3 amb backoff (10 s, 30 s, 90 s). Després d'un error de xarxa, no s'envia cap lectura nova fins a la següent.
- Interval de producció: 60 s (`update_interval`).
- OTA i API nativa xifrades; sense deep sleep.

## Validació i compilació

- `esphome config example-node.yaml` requereix que substituïu tots els valors d’exemple pels vostres secrets (ESPHome 2026.11.3).
- `esphome compile`: **no executat** en aquest entorn (requereix descarregar el toolchain d'ESP-IDF).

## Preparar secrets

```bash
cd firmware
cp secrets.example.yaml secrets.yaml
openssl rand -base64 32     # api_key_b
openssl rand -base64 24     # ota_password_b
```

Configura l’URL d’ingestió de la teva instal·lació a `example-node.yaml`. Posa `device_key_b` amb la clau que mostra la pantalla de dispositius en crear `example-node`.

## Primera càrrega (USB)

```bash
esphome run example-node.yaml --device /dev/cu.EL_TEU_PORT
```

## Actualització remota per Wi-Fi

```bash
esphome run example-node.yaml --device 192.0.2.10
```

## Afegir un dispositiu

Copia `example-node.yaml` com `mesural-c.yaml`, canvia `device_id`, `name`, la clau d'API, la contrasenya OTA i `device_key_*`, i dona d'alta el dispositiu a l'aplicació.
