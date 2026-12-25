# Còpies de seguretat i restauració

La base de dades SQLite utilitza WAL, de manera que **no s'ha de copiar el fitxer actiu directament amb cp**: el fitxer -wal pot contenir dades encara no incorporades al .sqlite3.

## Còpia consistent (amb l'aplicació en marxa)

```bash
cd /opt/mesural-home
./deploy/backup.sh
```

Aquest script executa `python -m mesural.backup backup` dins del contenidor i verifica `PRAGMA integrity_check` sobre el resultat, que queda en el volum `mesural-home-backups`.

També es pot executar manualment:

```bash
docker compose exec -T mesural python -m mesural.backup backup /data/mesural.sqlite3 /backups/manual.sqlite3
docker compose exec -T mesural python -m mesural.backup verify /backups/manual.sqlite3
```

Programa una còpia diària amb cron i **copia el backup fora del VPS**, amb un mecanisme xifrat i retenció definida. No consideris els volums Docker una segona còpia.

## Restauració (aturada de servei)

1. Verifica que el fitxer de backup existeix i és correcte.
2. Atura el servei: `docker compose stop mesural`.
3. Restaura a través d'un contenidor efímer:

   ```bash
   docker compose run --rm --no-deps mesural python -m mesural.backup restore /backups/mesural-YYYYmmddTHHMMSSZ.sqlite3 /data/mesural.sqlite3
   ```

4. Torna a arrencar: `docker compose up -d --wait` i comprova `/api/health`.

**Important:** en restaurar un backup anterior a una migració, el codi que s'arrenca ha de ser compatible amb l'esquema restaurat. No facis `docker compose down -v`: esborraria els volums.

Valida la restauració periòdicament en un entorn aïllat. El script `deploy/test-backup-restore.sh` és una prova d'integració amb volums temporals.
