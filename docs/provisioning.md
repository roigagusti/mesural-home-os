# Provisioning i firmware compartit (perfil ESP32 + DHT22 a GPIO4)

Aquest document descriu el que **està implementat**, el que **s'ha verificat**, i el que **encara només està
verificat en proves automàtiques o en simulació** i requereix una placa real. No dona per vàlid el provisioning
ni l'OTA remota fins que s'hagi provat en hardware (vegeu la secció de proves físiques).

## Arquitectura

- Un sol firmware per perfil i versió. **No conté cap credencial**: ni claus, ni codis de vinculació, ni Wi-Fi.
- Cada dispositiu genera la seva pròpia clau (256 bits aleatoris) a la primera arrencada i la guarda a NVS. Només
  surt del dispositiu el seu SHA-256.
- El codi de vinculació (`pairing_id`, 128 bits aleatoris) s'imprimeix a la consola sèrie en cada arrencada. El
  panell el llegeix per USB i vincula el dispositiu un cop un usuari amb sessió l'ha confirmat.
- Wi-Fi: `improv_serial` (components oficials d'ESPHome) des del navegador per USB.
- Actualitzacions: el panell fixa una versió objectiu per dispositiu. El dispositiu la descarrega per HTTPS, la
  verifica i només llavors la instal·la.

## Implementat

**Backend** (`backend/mesural/provisioning.py`, `app.py`)
- Registre (`POST /device/v1/pairing`, sense sessió, idempotent per a la mateixa clau), consulta d'estat per clau,
  vinculació des del panell (`POST /api/provisioning/claim`, un sol ús, caducitat de 24 h).
- Rotació de clau: el dispositiu afegeix una clau *pendent*; la clau antiga segueix vàlida fins que la nova es
  confirma amb una lectura correcta. Sense bloqueig si el procés s'interromp.
- Recuperació: vincular un identificador existent substitueix la clau (les antigues queden revocades a l'instant)
  i **conserva l'històric, les lectures i les ubicacions**. La UI ho exigeix amb una confirmació explícita.
- Actualització: `POST /api/devices/{id}/update` només accepta versions autoritzades del perfil del dispositiu.
  El dispositiu només pot descarregar la versió que el panell li ha fixat (`/device/v1/{id}/firmware/{v}.bin`).
- Carregar releases: cada fitxer ha de coincidir amb el seu SHA-256 i la seva mida, i ha de contenir la identitat
  de la imatge (`MESURAL-FW|<perfil>|<versió>|END`). Si no, no es publica.
- Dispositius desactivats o amb credencials revocades reben 403/401 en qualsevol endpoint del dispositiu.
- **Intèrval de lectura**: el servidor el guarda per dispositiu (`expected_interval_seconds`, entre 30 i 86400 s,
  validat també en vincular) i el lliura a `GET /device/v1/{id}/config`. Des de 2.1.0, el firmware el fa servir com a període entre despertars.
- **Caducitat de la vinculació**: un codi caducat no es pot vincular (410), però un dispositiu que segueix esperant
  el torna a registrar amb el mateix identificador i el mateix hash de clau; el servidor renova la finestra de 24 h.
  Ho fa només amb la clau original (un altre hash rep 409).
- **Immutabilitat de les releases**: una versió publicada conserva el seu SHA-256. Si una imatge posterior porta bytes
  diferents amb la mateixa versió, l'entrada es rebutja i es registra com a error. Les imatges es copien a
  `firmware-store/` al costat de la base de dades (volum de dades), de manera que una release continua disponible
  encara que una implementació posterior ja no la porti empaquetada. Abans de servir-la, el servidor torna a
  verificar el SHA-256; si no coincideix, no la serveix.

**Firmware** (`firmware/components/mesural_config/`)
- Clau, `pairing_id` i identitat a NVS; enrolament, sondeig de vinculació, rotació amb confirmació.
- **Rollback d'ESP-IDF activat** (`CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE`, `CONFIG_APP_ROLLBACK_ENABLE`). Partició
  OTA dual (`ota_0`/`ota_1`, 1,75 MB cadascuna).
- OTA: descàrrega per HTTPS amb validació de certificat (bundle d'ESP-IDF) a la partició inactiva, amb SHA-256 en
  streaming, comprovació de mida, de nom de projecte (`mesural-e32-dht22`) i de la identitat de la imatge.
  `esp_ota_set_boot_partition` només es crida si tot és correcte.
- **Validació després de reinici**: la imatge nova queda en `PENDING_VERIFY`. Es marca vàlida només quan el
  servidor accepta una petició autenticada (`GET /device/v1/{id}/config` amb codi 200). Si no ho fa en 10 minuts,
  el firmware fa `esp_ota_mark_app_invalid_rollback_and_reboot`.
- Versió que ha fallat: si una instal·lació es reverteix, la versió es guarda a NVS (`ota_failed`) i no es torna a
  instal·lar en bucle.
- **Intèrval**: en rebre'l del servidor s'aplica reiniciant el sondeig del DHT22 (`set_reading_poller`) i es guarda a
  NVS en la versió 2.0.x. A partir de 2.1.0 l'interval determina el repòs, es desa amb una clau NVS vàlida
  (`interval_s`), i la configuració es consulta en cada despertar. Un canvi al panell s'aplica la propera vegada
  que el dispositiu es connecta (pot trigar fins a l'interval que ja tenia programat).
- **Registre (2.0.1)**: un identificador de vinculació guardat localment **no** vol dir que el servidor el conegui.
  El dispositiu no es considera registrat fins que `POST /device/v1/pairing` respon 202, i ho reintenta cada 60 s o
  en tornar la Wi-Fi. Si el servidor respon 404 o 409, el dispositiu genera un codi nou i el registra. Si respon
  `expired`, o el sondeig retorna 401/404, torna a registrar-se. Els registres i les respostes HTTP es mostren al monitor.
- **Lectures (2.0.1)**: l'acció HTTP és dins d'un `if` que comprova el dispositiu, la Wi-Fi, una URL d'ingestió HTTPS,
  la clau i una lectura vàlida. Un `return` dins d'un lambda només surt d'aquell lambda, per això la comprovació
  no és només un `return`.
- **Rotació i talls de corrent**: la clau nova es guarda com a pendent abans de demanar-la al servidor. Si el servidor
  ja l'ha promogut i el dispositiu es reinicia abans de desar-la, la lectura amb la clau nova és acceptada i
  és el que permet desar-la localment (la confirmació repetida rep 401, i això no bloqueja res).

**Panell i UI** (`frontend/src/pages/Provisioning.tsx`, `Devices.tsx`, `lib/serialPairing.ts`)
- Assistent: requisits i diagrama de connexió del DHT22, identificador validat, detecció de duplicats amb
  recuperació explícita, instal·lació per USB (ESP Web Tools), lectura del codi per Web Serial, vinculació,
  verificació de la primera lectura autenticada.
- Lectura del codi (`readPairingCode`): temps màxim de 60 s que també talla un `read()` bloquejat; cancel·lació;
  alliberament del lector i tancament del port en totes les sortides; cable desconnectat; port ocupat; permís
  denegat; buffer limitat a 8 KB.
- Pàgina del dispositiu: versió instal·lada, versió objectiu, estat de l'actualització (sol·licitada, descarregant,
  instal·lant, completada, fallida, amb el text que indica que la versió anterior continua funcionant), i
  cancel·lació només mentre hi ha una actualització activa.

## Repòs automàtic (2.1.0)

El perfil ESP32 + DHT22 entra sempre en *deep sleep* després d'una lectura acceptada i una consulta de configuració.
No hi ha cap selector de mode: només cal determinar l'interval de lectura habitual al panell.
El temporitzador RTC intern desperta la placa; **no** cal cap pont al GPIO0/EN ni cap altre canvi al cablejat.
En cada despertar: Wi-Fi → configuració i OTA pendent → lectura DHT22 → enviament HTTPS amb HTTP 204 → repòs.
El firmware resta el temps actiu a l'interval i conserva almenys 5 s de repòs. La cadència real pot variar lleugerament
pel temps de connexió, el reinici i la precisió del rellotge RTC.

La placa no dorm mentre espera vinculació, durant una descàrrega OTA o mentre una imatge OTA encara no ha estat
validada. Aquest últim cas conserva el límit de verificació de 10 min. Si falla la Wi-Fi, el DHT22 o el servidor,
un dispositiu ja vinculat i verificat deixa d'iniciar operacions noves després d'uns 90 s i ho torna a intentar en
el següent despertar; les peticions en curs poden allargar aquest temps. La clau, Wi-Fi i interval es conserven a NVS.
No hi ha cua de lectures persistents fora de línia: si no s'obté una acceptació en el cicle, la placa torna a mesurar en
despertar. Els reintents d'una lectura durant el mateix cicle reutilitzen el seu identificador aleatori de 128 bits.
El rellotge `millis()` no s'utilitza com a identificador entre arrencades.

### Prova física abans d'actualitzar la resta de dispositius

1. Desplegueu una release compatible compilada per a la vostra instal·lació; el build genera el manifest i els binaris OTA i de fàbrica amb SHA-256.
2. En un ESP32 de prova que ja envia lectures, fixeu l'interval a 60 s i seleccioneu l'OTA 2.1.0.
   Si l'OTA no s'ha validat mai en aquesta placa, tingueu disponible el cable USB com a recuperació.
3. Espereu a la següent consulta de la versió antiga (cada 15 min) o premeu EN per reiniciar-la.
   Per USB, feu servir l'opció d'actualització **sense esborrar**, no la instal·lació de fàbrica.
4. Confirmeu tres lectures consecutives i diferents dates de recepció al panell, sense tocar la placa.
   A la consola amb DTR/RTS inactius han d'aparèixer `reading accepted`, `deep sleep for` i,
   a la següent arrencada, `wake source: RTC timer`. Durant el repòs és normal que no hi hagi logs.
5. Canvieu l'interval a 120 s. El dispositiu l'aplicarà a la següent comunicació. Proveu també un tall de Wi-Fi
   i el retorn de la xarxa, i una actualització OTA posterior mentre la placa és en repòs.
6. Repetiu alimentant la placa amb la bateria i mesureu el consum real. El LED, el regulador, el convertidor
   USB-sèrie i el DHT22 poden continuar consumint; el repòs del xip no implica que tota la placa consumeixi
   només uns microampers.

L'actualització no és instantània mentre la placa dorm: s'aplica quan torna a connectar. Per despertar-la abans,
premeu EN/RESET (no BOOT/GPIO0). La prova física del repòs i del despertar encara està pendent.

## Verificat automàticament

| Comprovació | Resultat |
|---|---|
| Backend `pytest` | 145 proves: vinculació, caducitat i renovació, rotació amb talls, intèrval, immutabilitat i emmagatzematge de releases, descàrregues |
| Frontend typecheck (`tsc -b`) i `vite build` | sense errors |
| Vitest (unitàries) | 22 proves: lector de codi (USB simulat), identificador |
| Playwright E2E (CI, job `e2e`) | 160 execucions (4 vistes): 151 passen i 9 s'ometen per disseny (proves només de tauleta/mòbil o només d'escriptori). Dades de demostració reals del backend. **Simulat**: port USB i API de l'assistent de provisió (`navigator.serial` substituït a `provisioning.spec.ts`) |
| Compilació real del firmware | ESPHome 2026.11.3 + ESP-IDF 5.5.6, perfil `esp32-dht22-gpio4` |
| Release (`build_release.py`) | `.ota.bin` i `.factory.bin` amb SHA-256 i identitat; el backend l'accepta |
| `actionlint` | sense errors |

Les proves E2E **no** demostren res sobre el comportament real del port USB, de la placa ni de la xarxa. Serveixen
per a la UI i per al tractament d'errors. El job `e2e` de CI arrenca el backend amb `scripts/e2e-demo-server.sh`
(només desenvolupament: el mode demo i el bypass d'autenticació es refusen en producció) i bloqueja la imatge si falla.

**Proves de placement a tauleta i mòbil**: fallaven en executar-se sobre una base de dades compartida. El sensor
Cuina s'arrossegava 30 px cap avall-esquerra a cada execució, arribava a la vora del plànol (`y = 1`) i el desat no
creava cap interval (el backend descarta els canvis idèntics). Ara la prova arrossega cap al centre del plànol, de
manera que sempre canvia la posició. El canvi de codi d'aquesta PR no modifica el comportament de placement.

## Què NO està verificat (requereix hardware)

- Generació de clau i persistència a NVS en una placa real.
- Instal·lació per ESP Web Tools i arrencada de la imatge de fàbrica.
- Lectura del codi de vinculació per Web Serial amb el port real (permisos, cable, port ocupat).
- Wi-Fi per `improv_serial`.
- Lectures del DHT22 i enviaments HTTPS a Mesural Home.
- **OTA remota per HTTPS**: descàrrega, verificació i reinici.
- **Rollback real**: imatge que no arrenca, imatge que arrenca però no contacta el servidor, tall d'alimentació durant
  la descàrrega, la instal·lació i el primer arrencada.
- Recuperació sense USB quan la versió anterior és arrencable.
- **Intèrval de lectura aplicat a la placa**: el servidor el guarda i el firmware el compila, però el canvi només
  es comprova al dispositiu real (cronometreu les lectures després de canviar-lo al panell).
- **Renovació de caducitat i rotació amb tall de corrent** al dispositiu real (les regles són als tests del servidor).

## Garanties de seguretat i límits (honestos)

| Aspecte | Què garanteix | Què NO garanteix |
|---|---|---|
| HTTPS amb validació de certificat | Confidencialitat i integritat del transport; la imatge no es pot alterar en trànsit sense que el TLS falli. | No hi ha *certificate pinning*: un CA comprometit o un certificat emès indegudament podria interceptar. |
| SHA-256 de la imatge | Detecta corrupció i qualsevol diferència amb el manifest. | **No és autenticitat**: el manifest i la imatge arriben del mateix servidor. Un servidor compromès pot publicar una imatge vàlida però maliciosa. SHA-256 no és una signatura. |
| Identitat de la imatge (`MESURAL-FW|…`) | Relaciona el binari amb el perfil i la versió que el manifest autoritza. Evita instal·lar un perfil equivocat. | No és autenticitat: qui pot escriure la imatge també la pot marcar. |
| Clau per dispositiu | Autentica el dispositiu davant del servidor. Només el hash es guarda al servidor. | La clau està a NVS **sense xifrar** (no hi ha xifrat de flaix). Algú amb accés físic i lectura del flaix pot extreure-la. |
| Rollback | Si la imatge nova no es valida en 10 minuts (o no arrenca), es torna a l'anterior **sense USB**. | No protegeix d'una imatge maliciosa però arrencable. No hi ha *anti-rollback* (`secure_version`): es podria reinstal·lar una versió antiga vulnerable. |
| Tall d'alimentació | La descàrrega és a la partició inactiva i no canvia l'arrencada fins que la imatge és verificada. Un reinici abans de la confirmació torna a la versió anterior. | Prova de tall real pendent (vegeu les proves físiques). |

### Signatures d'aplicació (avaluació, **no implementat**)

- **Secure Boot v2** verifica signatures al bootloader, però és irreversible (escriu eFuses) i això queda fora
  d'aquest abast. Cap eFuse s'ha cremat ni s'ha activat Secure Boot.
- **Signatura d'aplicació a nivell de manifest** és viable amb biblioteques establertes: ECDSA P-256 amb SHA-256
  verificada amb mbedTLS, que ja forma part d'ESP-IDF. La clau pública aniria fixada al firmware i la privada
  només a un entorn de signatura fora de CI. No s'ha escrit cap algoritme propi.
- **Bloquejant**: cal una cerimònia de claus (generació, custòdia, rotació). Fins que això existeixi no
  s'ha d'activar l'OTA remota més enllà de l'ús personal del propietari.

Recomanació: incloure la signatura de manifest abans de considerar l'OTA remota com a segura.

## Validació física pas a pas (des del navegador)

Placa de prova: una ESP32 pròpia amb un DHT22 pròpi. **No** connecteu ni flasheu Mesural B. Cap pas crema eFuses
ni activa Secure Boot.

1. **Instal·lació 2.0.0 per USB**: al panell, *Dispositius → Nou dispositiu*. Seguiu l'assistent fins a *Instal·la*
   i escolliu el port de la placa. Espereu el missatge d'èxit abans de continuar.
2. **Wi-Fi**: la Wi-Fi arriba a la placa per `improv_serial` (no es compila cap credencial). Configureu la xarxa des de
   l'instal·lador i confirmeu que la placa es connecta. Si l'instal·lador no ofereix aquest pas, és un defecte a
   reportar, no un pas que es pugui saltar. Les credencials es queden a la placa, mai al servidor.
3. **Registre**: llegiu el codi de vinculació amb *Llegeix el codi* (o copieu la línia `Mesural pairing code:`) i
   vinculeu el dispositiu. Comproveu que apareix a la llista.
4. **Lectures**: espereu la verificació *Lectura autenticada rebuda*. Després, comproveu que la temperatura i la
   humitat arriben a la pàgina del dispositiu, amb data i hora coherents.
5. **Talla USB i alimentació independent**: desconnecteu el cable USB i alimenteu la placa amb una font externa.
   Verifiqueu que segueix enviant lectures sense USB.
6. **Publicar 2.0.1**: la versió 2.0.1 ja és al repositori (`firmware/VERSION`, `CHANGELOG-2.0.1.txt`). El job
   build local per a la instal·lació la genera; després d'importar-la el panell l'ofereix per a aquest dispositiu. Una versió publicada no es pot substituir
   (és immutable): qualsevol canvi de firmware posterior requereix una versió nova.
6b. **Actualització per USB sense esborrar**: a la fitxa del dispositiu, *Actualitza per USB*. Verifiqueu que la
   versió instal·lada passa a 2.0.1 i que el dispositiu **conserva** el mateix identificador, la Wi-Fi i l'historial.
7. **Actualització remota**: al dispositiu, *Actualitza per OTA* → 2.0.1. Verifiqueu les etapes (sol·licitada →
   descarregant → instal·lant → completada) i que la versió instal·lada és 2.0.1 només després que el servidor
   respongui a una petició autenticada amb aquesta versió.
8. **Preservació**: després de l'OTA, comproveu que el dispositiu **conserva** el mateix identificador, la mateixa
   credencial (no ha tornat a vincular-se), la configuració Wi-Fi (no us l'ha de tornar a demanar) i que les lectures
   anteriors a l'actualització continuen a l'historial.
9. **Xarxa tallada després de la validació**: amb la 2.0.1 ja validada, tallar la xarxa **no** provoca rollback (la
   imatge ja és vàlida). La placa ha de tornar a enviar lectures quan la xarxa torni. Això és el comportament esperat.
10. **Rollback provocat (opcional, risc baix)**: només amb una release de prova preparada específicament, que no
    contacti el servidor, i mai publicada per a altres dispositius. Verifiqueu que després de 10 min torna a l'anterior
    sense USB i que apareix com a *fallida* al panell.
11. **Rotació de clau**: des del panell, *Regenera la clau*. Verifiqueu que les lectures continuen abans i després,
    i que la clau antiga deixa de funcionar.
12. **Caducitat**: deixeu un dispositiu nou sense vincular més de 24 h. Verifiqueu que
    el codi es renova en tornar a registrar-se i que es pot vincular.

Registreu per a cada pas: el número de sèrie de la placa, la versió, la data i una captura del monitor sèrie.

## Actualització per USB sense esborrar (2.0.1)

El `factory.bin` és la imatge completa de la flaix, amb la NVS (clau del dispositiu, vinculació i Wi-Fi). Flashejar-lo
sobre una placa ja instal·lada esborraria tota la identitat. La via d'actualització escriu només:

- el bootloader i la taula de particions (0x1000–0x9000, extrets del `factory.bin` pinnejat),
- la partició `otadata` buidada (0xFF), perquè el bootloader arrenqui `ota_0`,
- l'aplicació `.ota.bin` a `ota_0`.

No toca la NVS, `phy_init` ni `ota_1`. Les dades surten del fitxer amb SHA-256 verificat. Els endpoints són
`/api/firmware/{perfil}/{versió}/update.json` i `.../update/{boot|otadata|app}.bin` (sessió de panell). La pàgina del
dispositiu ofereix l'última versió autoritzada. **No està provat en hardware**: cal la prova física abans de confiar-hi.

## Còpies de seguretat de les releases

El firmware publicat viu a `firmware-store/`, al costat de la base de dades (volum de dades). Les còpies de
`mesural.backup` (les mateixes que fan `deploy/backup.sh` i el desplegament) l'inclouen automàticament:

- `mesural-<data>.sqlite3`: la base de dades, com abans. Les còpies antigues sense carpeta es restauren igual.
- `mesural-<data>.firmware/`: una còpia de cada imatge emmagatzemada i un `manifest.json` amb el SHA-256 i la mida.

Garanties (verificades a `backend/tests/test_backup.py`): una còpia no es crea si la base de dades té releases i
la carpeta és buida; la verificació falla si una imatge està alterada o si falta una release que la base de dades
té fixada; la restauració rebutja, abans de tocar la base de dades, un fitxer que existeix amb bytes diferents
(immutabilitat). Restaurar mai esborra imatges que la còpia no té.

Per restaurar, atureu l'aplicació i executeu `python -m mesural.backup restore <còpia>.sqlite3 <destí>.sqlite3`
(la carpeta `firmware-store` es restaura al costat del destí).

## Bloquejants pendents que requereixen hardware

- Totes les proves de la secció anterior (1–12).
- Decisió i implementació de la signatura d'aplicació del manifest (requereix una cerimònia de claus).
- Activar un *anti-rollback* (`secure_version`) abans de publicar versions de seguretat.
