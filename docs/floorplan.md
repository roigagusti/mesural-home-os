# Plànol de l'habitatge

Les instal·lacions reals comencen sense plànol ni estances. El mode demo genera una planta
rectangular completament fictícia amb lectures sintètiques, en una base separada.

## Configuració

A **Configuració** del panell, pugueu una imatge PNG, JPEG o WebP (màxim 5 MiB, 16 milions de
píxels). El servidor la converteix a WebP sense metadades i la desa a SQLite amb les
dimensions i el checksum. Només una sessió autenticada la pot descarregar; no es desa sota
els assets públics ni es guarda en memòria cau. La còpia de seguretat de SQLite inclou la imatge.

Afegiu estances dibuixant els vèrtexs dels seus polígons, en ordre. La geometria, el nom,
l'alçada i la superfície manual es poden editar. No s'esborren estances automàticament:
els seus identificadors són referències de l'historial dels sensors.

En substituir el plànol quan ja hi ha geometria o posicions de sensors, s'ha de confirmar que
conserva el mateix enquadrament; amb una imatge prèvia, també ha de tenir la mateixa proporció.
No es transformen les posicions existents ni es reinterpreten automàticament lectures antigues.

## Geometria

- Coordenades normalitzades 0..1, independents de la resolució, respecte del plànol desat.
- L'amplada real es configura manualment o amb la distància entre dos punts.
- La superfície calculada utilitza la proporció real de la imatge, l'escala i el polígon.
- El volum requereix l'alçada lliure informada. No s'inventen dimensions físiques.
- El moviment dels sensors crea intervals de col·locació; l'historial no es reescriu.

## Migració des d'una versió amb imatge empaquetada

Abans d'actualitzar, exporteu la imatge de la vostra instal·lació **directament** al volum de
dades, amb el nom `floorplan-import.webp`, i feu una còpia verificada de SQLite i de releases
de firmware. Seguiu [el procediment de desplegament](deployment.md#upgrade-from-a-bundled-plan).
La nova versió la importa una sola vegada, sense sobreescriure una imatge ja configurada ni
modificar els identificadors, la geometria, l'escala o les lectures existents.
