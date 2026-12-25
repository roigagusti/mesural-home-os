# Apple Home / HomePod

El HomePod mini i HomePod de segona generació poden proporcionar temperatura i humitat a Casa. Mesural
no intenta connectar-se directament al HomePod: rep lectures HTTPS d'una drecera d'Apple. El sensor
és un dispositiu `Apple Home` amb perfil `apple-home`, sense firmware ni instal·lació per USB.

1. Dispositius → Nou dispositiu → Apple Home / HomePod.
2. Tria el nom, identificador (p. ex. `homepod-sala`) i l'interval **esperat** (3600 s per una lectura cada hora).
   L'interval només controla la frescor al panell; no programa la drecera.
3. Copia l'URL i la clau privada mostrada una sola vegada. No comparteixis la drecera amb la clau inclosa.
4. A Dreceres: Obtenir estat de Casa per a temperatura i humitat. Converteix temperatura a °C i assegura
   que la humitat és numèrica entre 0 i 100, no una fracció entre 0 i 1.
5. Obtenir contingut de l'URL: POST, capçaleres `Content-Type: application/json` i `X-Device-Key: <clau>`,
   cos JSON amb camps numèrics `t` i `h`. Per exemple:

```json
{"t": 19.5, "h": 63}
```

6. Executa-la i comprova la primera lectura. HTTP 204 indica acceptació. HTTP 401 indica clau incorrecta,
   i 422 indica camps o valors invàlids. Conserva la verificació HTTPS.
7. A Casa → Automatització, usa un horari i «Convertir en drecera» per reproduir les accions. Comprova
   que la central de Casa envia dades fins i tot amb l'iPhone bloquejat. La repetició nativa per hora
   pot requerir diferents horaris diaris. No està validada físicament.

Si perds la clau, regenera-la a la fitxa del dispositiu. Es revoca l'antiga a l'instant; actualitza
la capçalera a totes les automatitzacions. Les lectures i ubicacions no canvien.
No activis OTA ni comparteixis les credencials d'usuari amb les dreceres: només cal la clau del sensor.
