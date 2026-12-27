# Càlculs tèrmics

## Punt de rosada (Magnus)

Fórmula de Magnus amb les constants de Alduchov i Eskridge (1996):

- `γ = ln(RH/100) + b·T / (c + T)`
- `Td = c·γ / (b − γ)`
- `b = 17,62`, `c = 243,12 °C`, `T` en °C, `RH` en %.

Vàlid aproximadament entre −45 °C i 60 °C. Retorna `null` si RH ≤ 0 o > 100.

Exemple de test: 20 °C i 50 % RH → 9,26 °C.

## Velocitat de refredament (°C/h)

Pendent de regressió lineal per mínims quadrats sobre les lectures calibrades de la finestra. Cal un mínim de 3 punts per al càlcul de backend i de 10 mostres per marcar la sèrie com a `insufficient_data` a l'anàlisi.

## Temps per perdre 1 °C i 2 °C

Temps des de la primera lectura de la finestra fins a la primera lectura en què la temperatura és ≥ 1 °C (o 2 °C) per sota de la inicial. Si no s'assoleix, es retorna `null`.

## Risc de condensació

Compara la temperatura superficial amb el punt de rosada ambiental:

- marge ≤ 0 °C → `possible`
- 0 < marge ≤ 2 °C → `watch`
- marge > 2 °C → `none`

És un **indici**, no un diagnòstic. Requereix sensor superficial i sensor ambiental amb humitat, a la mateixa zona.

## Mitjanes interiors

- La mitjana interior exclou sensors exteriors (`is_exterior` o `measurement_type = ambient_exterior`).
- Només entren lectures actuals (`is_current`); lectures antigues no es presenten com a actuals.
- Els sensors de superfície no es barregen amb els ambientals en la mitjana d'ambient.

## Calibratge

Lectura crua + `offset` → valor calibrat en consulta. La lectura crua mai no es modifica.

## Estats

- `online`: l'última lectura és dins de 3× l'interval esperat.
- `stale`: fora d'aquest marge.
- `never_seen`: cap lectura.
- `disabled`: dispositiu desactivat.
