# steam-backlog: solución, arquitectura y algoritmos

Este documento explica qué hace el sistema, cómo está montado y cómo decide qué
recomendar. Para instalarlo y usarlo, mira el [README](../README.md). El diseño
original está en
[docs/superpowers/specs/2026-11-07-bot-recomendador-design.md](superpowers/specs/2026-11-07-bot-recomendador-design.md).

---

## 1. La solución

### El problema

Una biblioteca de Steam con cientos de juegos, entre propios y compartidos por
Family Sharing (unos 400 en el caso real). Muchos no se han empezado y otros se
dejaron a medias. Cuando hay un rato para jugar, cuesta elegir.

### Qué hace

1. **Inventario.** Un job diario exporta la biblioteca, la propia y la familiar,
   y la mantiene en `backlog.csv` con un estado por juego (`pendiente`,
   `jugando`, `terminado`, `abandonado` o `descartado`). Del mismo tirón lee la
   lista de deseos, con la fecha de salida de lo que todavía no está.
2. **Enriquecimiento.** Por cada juego obtiene sus géneros, sus tags con peso,
   sus reseñas y su duración en HowLongToBeat.
3. **Perfil de gusto.** Cruza las horas jugadas con los tags de cada juego y lo
   que se ha terminado o dejado. Con eso puntúa cada pendiente y le asigna un
   motivo («porque jugaste X»), al estilo de Netflix.
4. **Bot de Telegram.** Se le habla por comandos o con texto libre: «algo
   tranquilo», «rol por turnos parecido al Baldur's Gate 3», «¿esos los tengo?»,
   «me he pasado el Awakened», «¿cuándo sale el nuevo de The Expanse?».
   Recomienda, enseña fichas y cambia estados.

### Principios de diseño

| Principio | Cómo se aplica |
|---|---|
| **El LLM no elige juegos** | Claude solo traduce el texto libre a una petición estructurada (filtros, una ficha, cambios de estado) y escribe una frase de introducción. Qué juegos salen y en qué orden lo decide código determinista y testeable. Así no puede inventarse juegos que no tienes. |
| **Sin IA también funciona** | Si la API falla o se acaba el presupuesto, el bot responde con las recomendaciones de siempre. Todos los comandos con `/` funcionan sin IA. |
| **Privacidad por diseño** | En git solo se versiona `backlog.csv` (appid, nombre, estado, prioridad y notas), sin SteamIDs ni horas. Las claves van en `.env` y los datos crudos en `data/`, y ambos están en `.gitignore`. |
| **Coste acotado** | Se registra lo que gasta de verdad cada llamada, hay un tope mensual con aviso al 80 % y corte al 100 %, y se usa Haiku. Una consulta en texto libre cuesta unos 0,0007 $. |
| **Sin infraestructura expuesta** | El bot usa long polling: no abre puertos. Solo atiende a un `chat_id` y el resto queda registrado en el log. |
| **Un solo usuario y un solo proceso** | Es un monolito modular en un Mac mini, sin base de datos. El estado vive en ficheros (CSV y JSON) que se escriben de forma atómica. |

---

## 2. Arquitectura

### Vista general

```mermaid
flowchart LR
    subgraph Fuentes externas
        SAPI[Steam Web API<br/>GetOwnedGames<br/>IFamilyGroupsService<br/>IWishlistService]
        STORE[Tienda Steam<br/>appdetails]
        ISB[IStoreBrowseService<br/>GetItems + GetTagList]
        HLTB[HowLongToBeat]
        CLAUDE[Claude API<br/>Haiku 5.5]
        TG[Telegram Bot API]
        GH[GitHub]
    end

    subgraph Job diario 06:00
        EXP[export.py] --> WISH[wishlist.py] --> SYNC[sync_backlog.py] --> ENR[enrich.py] --> TASTE[taste.py] --> GIT[git_sync.py]
    end

    subgraph Bot siempre activo
        BOT[bot.py<br/>Telegram] --> CMD[commands.py<br/>lógica sin Telegram]
        CMD --> REC[recommender.py]
        CMD --> LLM[llm.py] --> USAGE[usage.py]
        CMD --> LIB[library.py]
        CMD -. tras marcar .-> TASTE
        CMD -. tras marcar .-> GIT
    end

    SAPI --> EXP
    SAPI & ISB --> WISH
    STORE & ISB & HLTB --> ENR
    LLM <--> CLAUDE
    BOT <--> TG
    GIT --> GH
```

### Módulos

| Módulo | Responsabilidad | Depende de |
|---|---|---|
| `src/config.py` | Rutas del proyecto y carga de `.env` | — |
| `src/export.py` | Steam API → `data/raw/steam_library.{csv,json}` (solo librería estándar) | Steam |
| `src/sync_backlog.py` | Añade los juegos nuevos a `backlog.csv` como `pendiente`; nunca toca las filas que ya existen | — |
| `src/enrich_sources.py` | Clientes HTTP de cada fuente, con `parse_*` puros (se prueban con respuestas grabadas) y `fetch_*` con límite de ritmo | tienda (y su búsqueda), IStoreBrowse, IWishlist, HLTB |
| `src/enrich.py` | Caché por appid en `games.json`; solo pide lo que falta | enrich_sources |
| `src/wishlist.py` | Lista de deseos + ficha de cada juego (nombre y fecha de salida) → `data/raw/wishlist.json` | enrich_sources, library |
| `src/library.py` | Lee y escribe `backlog.csv` (escritura atómica), horas jugadas, la vista de solo lectura de la biblioteca y la lista de deseos | config |
| `src/taste.py` | Perfil de gusto y puntuación de los pendientes → `profile.json`, `scores.json`; y cuánto encaja un juego que no tienes (`assess_outside`) | library |
| `src/outside.py` | Juegos de fuera: busca por nombre en la tienda y elige el juego (no su DLC ni su beta) | enrich_sources |
| `src/recommender.py` | Filtros, ranking, variedad y filas «Netflix». Puro: no sabe nada de Telegram ni del LLM | taste (vectores) |
| `src/llm.py` | Texto libre → `Request` (con tool use), intro breve y veredicto de un juego de fuera; comprueba el presupuesto antes de cada llamada | anthropic, usage |
| `src/usage.py` | Registro JSONL del uso real, precios, agregado mensual y nivel de presupuesto | — |
| `src/commands.py` | Un `Reply` por comando, más el texto libre, el marcado y el repaso. Sin Telegram, así se prueba con datos falsos | todo lo anterior |
| `src/bot.py` | Adaptador de Telegram: handlers, botones, memoria del chat, errores y menú | python-telegram-bot, commands |
| `src/git_sync.py` | `commit` + `pull --rebase` + `push` de `backlog.csv`, con un candado de fichero | git |
| `src/images.py` | URL de cada imagen de un juego y caché local en `data/images/` (para la web) | config |
| `src/notify.py` | Avisos del job diario por Telegram (hoy: el token de la familiar caducó) | config |

El reparto sigue una regla: **la lógica no conoce el canal**. `commands.py`
devuelve `Reply(text, buttons, shown, columns, photos)` y `bot.py` lo traduce a
Telegram. Una futura web reutilizaría `commands`, `recommender` y `taste` tal
cual.

### Datos

```
backlog.csv                      ← VERSIONADO. appid, name, estado, prioridad, notas
.env                             ← claves (ignorado)
data/                            ← todo ignorado
├── raw/steam_library.csv|json   ← export: origen, horas, fechas y dueños (SteamIDs)
├── raw/wishlist.json            ← lista de deseos: appid, prioridad, cuándo se apuntó,
│                                  nombre, reseñas, imágenes, deck y fecha de salida
├── enriched/
│   ├── games.json               ← por appid: géneros, categorías, tags{nombre: peso},
│   │                              reseñas, hltb_main/extra, images{tipo: URL},
│   │                              deck, early_access, release_date/note/display,
│   │                              items_at, fuentes que faltan
│   ├── playtime_cache.json      ← horas de juegos que desaparecen del export
│   ├── profile.json             ← vector de gusto {tag: peso}
│   └── scores.json              ← por pendiente: score, sim, quality, ancla, tags
│                                  compartidos y horas jugadas
├── raw/export_status.json       ← si el último export pudo leer la biblioteca familiar
├── images/<appid>/<tipo>.jpg    ← caché local de imágenes de la tienda (para la web)
├── prefs.json                   ← preferencias del chat (p. ej. {"deck": "jugable"})
├── llm_usage.jsonl              ← una línea por llamada a Claude con tokens y coste
├── logs/{daily,bot}.log
└── .git.lock                    ← candado entre el job y el bot
```

Las escrituras usan un fichero temporal y `os.replace`
(`library._atomic_write_text`), así que un lector nunca ve un JSON a medias. El
bot vuelve a leer los ficheros con cada mensaje (`load_store()`), de modo que
recoge lo que ha calculado el job sin reiniciarse.

### Infraestructura

Todo el backend corre en un **Mac mini (Apple M4, macOS 26)** conectado a la
red de casa. No hay nube propia, contenedores ni base de datos. El Mac **no
acepta ninguna conexión entrante desde internet**: todas las conexiones las
abre él hacia fuera, por HTTPS o por SSH en el caso de GitHub. El acceso de
administración entra por la red privada de Tailscale.

```mermaid
flowchart TB
    subgraph USER[Usuario]
        PHONE["📱 Móvil<br/>app de Telegram"]
        DEV["💻 Portátil de desarrollo<br/>repo + tests + Claude Code"]
    end

    subgraph CLOUD[Internet: servicios externos]
        TG["Telegram Bot API<br/>api.telegram.org"]
        ANT["Anthropic API<br/>Claude Haiku 5.5"]
        STEAM["Steam<br/>Web API · Store · IStoreBrowse"]
        HLTB["HowLongToBeat"]
        GH["GitHub<br/>repo público steam-backlog"]
    end

    subgraph HOME["Red de casa · router con NAT, sin puertos abiertos"]
        subgraph MAC["Mac mini M4 · macOS 26 · reposo desactivado · arranque tras corte de luz"]
            subgraph LD["launchd: servicios del usuario"]
                BOTSVC["com.steambacklog.bot<br/>KeepAlive · ThrottleInterval 30 s<br/>→ .venv/bin/python src/bot.py"]
                DAILY["com.steambacklog.daily<br/>todos los días a las 06:00<br/>→ scripts/daily.sh"]
            end
            subgraph FS["~/steam-backlog (clon de git)"]
                VENV[".venv · Python 3.12"]
                ENV[".env · claves"]
                DATA["data/ · raw, enriched,<br/>llm_usage.jsonl, logs"]
                CSV["backlog.csv (versionado)"]
            end
            KEY["~/.ssh/steam_backlog_deploy<br/>deploy key con escritura, solo este repo"]
            TS["Tailscale"]
        end
    end

    PHONE <-->|"MTProto · cifrado"| TG
    BOTSVC -->|"HTTPS 443 · long polling<br/>getUpdates / sendMessage"| TG
    BOTSVC -->|"HTTPS 443 · x-api-key"| ANT
    DAILY -->|"HTTPS 443 · API key + webapi_token"| STEAM
    DAILY -->|"HTTPS 443"| HLTB
    BOTSVC -->|"SSH 22 · deploy key<br/>push de backlog.csv"| GH
    DAILY -->|"SSH 22 · deploy key<br/>push del sync diario"| GH
    DEV -->|"SSH por Tailscale<br/>despliegue y logs"| TS
    DEV -->|"PR · merge"| GH
    BOTSVC --- FS
    DAILY --- FS
    KEY -.- BOTSVC
```

#### Conexiones

| Origen → destino | Protocolo | Autenticación | Para qué |
|---|---|---|---|
| Bot → Telegram | HTTPS 443, long polling | token del bot (`.env`) | recibir mensajes y botones, y responder |
| Bot → Anthropic | HTTPS 443 | `ANTHROPIC_API_KEY` (`.env`) | interpretar el texto libre y escribir la intro |
| Job → Steam | HTTPS 443 | `STEAM_API_KEY` + `STEAM_WEBAPI_TOKEN` (caduca en ~24 h) | export de la biblioteca propia y familiar; tags, reseñas y géneros |
| Job → HowLongToBeat | HTTPS 443 | — | duraciones |
| Bot y job → GitHub | SSH 22 | deploy key con escritura, limitada a este repo | push y pull de `backlog.csv` |
| Portátil → Mac | SSH dentro de la red privada de Tailscale | clave SSH del usuario | despliegue, logs, operación |
| Móvil → Telegram | app de Telegram | cuenta de Telegram | conversar con el bot; solo responde a `TELEGRAM_ALLOWED_CHAT_ID` |

Gracias al long polling no hace falta webhook, dominio ni certificado: el
bot pregunta a Telegram si hay mensajes nuevos.

#### Procesos y disponibilidad

- **Dos servicios `launchd` de usuario**, instalados con `ops/install_launchd.sh`
  a partir de `ops/launchd/*.plist`. Los dos escriben su salida en
  `data/logs/{bot,daily}.log`.
  - El **bot** arranca con `RunAtLoad` y `KeepAlive`: si el proceso muere,
    launchd lo vuelve a lanzar, con al menos 30 s entre intentos. Responde a
    cada mensaje en un hilo (`asyncio.to_thread`) para no bloquear el polling.
  - El **job diario** ejecuta `export → sync_backlog → enrich → taste →
    git_sync` y termina. Si falla el export, sigue con los datos del día
    anterior.
- **Energía.** El reposo del sistema está desactivado y el Mac arranca solo
  tras un corte de luz. Con eso, el bot vuelve a estar disponible sin
  intervención.
- **Concurrencia.** El job y el bot comparten disco y repo. Las escrituras son
  atómicas y git se serializa con un candado (`data/.git.lock`, `fcntl.flock`).
- **Instancia única.** Solo puede haber **un** proceso del bot a la vez, porque
  Telegram rechaza dos sesiones de polling con el mismo token. Para probar en
  el portátil hay que parar antes el servicio del Mac.
- **Huella.** Un proceso de Python siempre activo y menos de 1 MB en `data/`.
  Los únicos costes de terceros son las llamadas a Claude, que tienen tope
  mensual.

#### Despliegue

```mermaid
flowchart LR
    A["Portátil<br/>rama + tests"] -->|push| B["GitHub<br/>pull request"]
    B -->|merge| C["main"]
    A -->|"ssh por Tailscale"| D["Mac mini"]
    D --> E["git pull"] --> F["pytest"] --> G["python src/taste.py<br/>si cambió el perfil"] --> H["launchctl kickstart -k<br/>com.steambacklog.bot"]
    C -.->|"pull por SSH con la deploy key"| E
```

No hay CI/CD automático: el despliegue es manual y lleva cuatro comandos.
Que el bot arranque se comprueba en `data/logs/bot.log` («Bot arrancado; solo
respondo al chat …») y con `launchctl list | grep steambacklog`.

#### Estado, copias y recuperación

| Dato | Dónde | Si se pierde |
|---|---|---|
| `backlog.csv` (estados) | repo en GitHub, con historial | es lo único que no se puede regenerar, y git ya es la copia |
| `data/raw`, `data/enriched` | solo en el Mac | se regeneran con `scripts/daily.sh` (~15 min, por los límites de ritmo) |
| `playtime_cache.json` | solo en el Mac | se pierden las horas de juegos que ya no salen en el export |
| `llm_usage.jsonl` | solo en el Mac | se pierde el contador de gasto del mes |
| `.env` | solo en el Mac (y en el portátil para desarrollo) | hay que volver a generar las claves |

Para montar el sistema en otra máquina basta con clonar el repo, crear `.venv`,
copiar `.env`, añadir una deploy key, ejecutar `scripts/daily.sh` y
`ops/install_launchd.sh`. Los pasos están en el README.

#### Git como sincronización

El job y el bot hacen push de `backlog.csv`, así que los estados también
pueden editarse desde otro equipo. Antes del push se hace `pull --rebase`; si
hay conflicto, el commit se queda en local y se avisa en el log.

### Secuencia: un mensaje de texto libre

```mermaid
sequenceDiagram
    participant U as Usuario
    participant B as bot.py
    participant C as commands.free_text
    participant L as llm.py
    participant A as Claude (Haiku)
    participant R as recommender

    U->>B: «rol por turnos parecido al BG3»
    B->>C: texto + historial (3 turnos y juegos mostrados)
    C->>L: parse_request(texto, tags conocidos, historial)
    L->>L: ¿queda presupuesto?
    L->>A: system (reglas + 331 tags) + 9 herramientas, tool_choice=any
    A-->>L: set_filters{include_tags, like_game:"Baldur's Gate 3"}
    L-->>C: Request(kind=recommend, filters, game)
    C->>C: resuelve «Baldur's Gate 3» → appid
    C->>R: recommend(filters con like_appid)
    R-->>C: 5 recomendaciones con su motivo
    C->>L: write_intro(texto, recomendaciones)
    L->>A: (effort low)
    A-->>L: 1-2 frases
    C-->>B: Reply(intro + lista, shown=[…])
    B->>B: guarda el turno en el historial
    B-->>U: mensaje
```

---

## 3. Algoritmos

### 3.1 Export, biblioteca familiar y lista de deseos

- Los juegos propios salen de `IPlayerService/GetOwnedGames`, con horas
  exactas y última partida.
- Los compartidos salen de `IFamilyGroupsService/GetSharedLibraryApps`, una API
  no documentada que necesita un token de acceso de la tienda que caduca en
  unas 24 h. De ahí vienen el origen (`propio` o `compartido`), los dueños y la
  **fecha de adquisición** (`rt_time_acquired`).
- **El token de 24 h se renueva solo**, imitando lo que hace el navegador. En
  `STEAM_REFRESH_TOKEN` va la cookie `steamRefresh_steam` **entera** de
  `login.steampowered.com` (dura meses; en `store.` y en `help.` solo está
  `steamLoginSecure`, que se le parece pero es un token de acceso corto). Al
  empezar, el export hace un `GET` a
  `login.steampowered.com/jwt/refresh?redir=…ajaxgetasyncconfig` mandando esa
  cookie. Steam pasa por `store.steampowered.com/login/settoken`, que deja un
  `steamLoginSecure` nuevo, y el token del día es **el JWT de esa cookie**
  (`aud` «web:store», dura un día): `shared_games()` no cambia. Se sigue con un
  `CookieJar` de la librería estándar y un User-Agent de navegador.
- **Hasta diciembre de 2026 el token salía de otra parte:** del JSON de
  `ajaxgetasyncconfig` (`webapi_token`), al final de la redirección. El 8 de
  diciembre esa URL pasó a enseñar el historial de puntos en HTML, también en el
  navegador, y el job dejó de renovar. El aviso dijo «Caducó» aunque la cookie
  valía hasta 2027-06-06. Diagnosticado en el Mac: las cookies llegaban bien a
  la tienda, y el JWT de `steamLoginSecure` leyó la familiar (400 apps).
- **Lo que no funciona, y por qué.** `IAuthenticationService/GenerateAccessTokenForApp`
  (el camino de ASF y SteamKit) devuelve `x-eresult: 15` (AccessDenied) con esta
  cookie: su `aud` es `["web","renew","derive"]` y ese endpoint solo acepta
  tokens de cliente o móvil. Comprobado contra la API real.
- La cookie **no rota**: Steam no devuelve una nueva, así que el `.env` no se
  reescribe nunca. Si algún día rotara, habría que guardarla.
- Si el canje falla se usa `STEAM_WEBAPI_TOKEN` si lo hay, y si tampoco, el
  export degrada como siempre (ver 4). `export_status.json` guarda de dónde
  salió el token (`token_source`) y el error del canje (`refresh_error`) para
  que el aviso de Telegram sepa a quién echarle la culpa.
  `ops/steam_refresh_token.py` comprueba una cookie (caducidad, token del día y
  lectura de la familiar) antes de dejársela al job diario.
- Si un juego aparece en las dos fuentes, mandan las horas de `GetOwnedGames` y
  se añade la fecha de adquisición de la familiar.
- Las fechas anteriores al lanzamiento de Steam (2003-09-12) se descartan: la
  API a veces devuelve `1970-01-01`.

#### La lista de deseos (`wishlist.py`)

- `IWishlistService/GetWishlist/v1` va con el `STEAM_ID` y **sin API key ni
  token**, pero solo responde si «Detalles de juegos» del perfil está en
  Público. Devuelve `appid`, `priority` y `date_added`: **ni un nombre**.
- Los nombres (y las reseñas, las imágenes, la compatibilidad con Deck y la
  fecha de salida) salen de `IStoreBrowseService/GetItems`, que acepta **varios
  appids en una sola petición**: la lista entera se resuelve en lotes de 50
  (`fetch_item_cards`), no en una petición por juego. De estos juegos no se
  piden tags ni duración: no están en la biblioteca, así que no hay nada que
  puntuar.
- Una respuesta vacía **no es un fallo**: es lo que devuelve Steam con la lista
  vacía y también con el perfil cerrado, así que el aviso lo dice en vez de
  reventar. Si la petición falla, la escritura es atómica y se conserva la lista
  de ayer.
- **La precisión de la fecha se respeta.** De lo que aún no ha salido, Steam da
  o un texto ya traducido (`custom_release_date_message`: «Próximamente», «Por
  confirmarse») o una fecha con la precisión que haya anunciado la editora
  (`coming_soon_display`: `date_exact`, `date_month`, `date_quarter`,
  `date_year`). Se guardan los dos (`release_note`, `release_display`) porque
  con precisión de mes el día que manda Steam es de relleno: el bot dice «marzo
  de 2027», no «2027-03-20».

### 3.2 Enriquecimiento

| Fuente | Datos | Ritmo |
|---|---|---|
| `store.steampowered.com/api/appdetails` (`l=spanish`) | géneros, categorías («Un jugador»…), metacritic | 1 petición cada 1,5 s |
| `IStoreBrowseService/GetItems` + `GetTagList` | hasta 20 tags **con peso** y en español, reseñas (total y % positivo), **imágenes** (`include_assets`), compatibilidad con **Steam Deck** (`include_platforms`), acceso anticipado y fecha de salida con su precisión (`include_release`) | 1 por segundo |
| `IWishlistService/GetWishlist` | la lista de deseos: appid, prioridad y cuándo se apuntó (ver 3.1) | 1 por segundo |
| HowLongToBeat (`howlongtobeatpy`) | horas de la historia principal y con extras | 1 por segundo |
| `store.steampowered.com/api/storesearch` | búsqueda por nombre (solo el bot, para juegos que no tienes; ver 3.11) | con `appdetails`: 1 cada 1,5 s |

- Hay una **caché incremental**: cada entrada guarda en `missing` las fuentes
  que fallaron, y solo se repiten esas. Un «no encontrado» es un resultado
  válido y no se vuelve a pedir.
- Si una fuente responde con un **429**, se deja de consultar durante esa
  ejecución y se reintenta al día siguiente.
- En **HLTB** se limpian los ™ ® © del nombre, se busca y se acepta el mejor
  resultado solo si su similitud es ≥ 0,6. Si no, la duración se queda
  desconocida, que es mejor que una duración equivocada.
- **Imágenes.** `GetItems` devuelve los ficheros de cada juego y un patrón
  `asset_url_format` con la versión (`?t=…`). Se guardan como URLs absolutas de
  la CDN de Steam (`shared.akamai.steamstatic.com`): `header` 460×215, `capsule`
  616×353, `small` 231×87, `portrait` 600×900, `hero` 1920×620 e `icon` 32×32.
- **Steam Deck y salida.** `platforms.steam_deck_compat_category` da 0 sin
  probar, 1 no compatible, 2 jugable y 3 verificado. `is_early_access`,
  `is_coming_soon` y `steam_release_date` dicen si ya ha salido. Como Valve
  vuelve a probar juegos y los acceso anticipado acaban saliendo, `items` se
  vuelve a pedir cada 30 días (`items_at` guarda la fecha). Las entradas sin
  `items_at` lo piden en la siguiente ejecución.

### 3.3 Perfil de gusto (`taste.py`)

**Vector de un juego.** Se toman los 10 tags de más peso y se normalizan
respecto al primero, que vale 1. Si el juego no tiene tags, se usan sus géneros
con peso 1.

**IDF.** Un tag presente en media biblioteca (Acción, Aventura) dice poco del
gusto; uno raro (Agricultura, Roguelike) dice mucho. Cada peso se multiplica
por:

```
idf(t) = ln((1 + N) / (1 + df(t))) + 1
```

`N` es el número de juegos con vector y `df(t)` el número de juegos en los que
aparece `t`. El `+1` final garantiza que ningún tag desaparezca del todo.

**Peso de cada juego jugado:**

```
w(j) = ln(1 + horas_j) × (1,5 si se jugó en los últimos 180 días, si no 1) × E(estado_j)

E: terminado 1,5 · jugando 1,2 · pendiente 1 · abandonado −0,5 · descartado −0,5
```

- El **logaritmo** evita que un juego de 500 h (un multijugador eterno) domine
  el perfil: 500 h pesan unas 2,6 veces lo que 10 h, no 50.
- La **recencia** hace que el perfil siga los gustos actuales.
- El **estado** cierra el ciclo: lo que se dice en el bot («me aburre») resta.
  Por eso el perfil puede tener componentes negativas.

**Perfil:** `P = normalizar_L2( Σ_j w(j) · v(j) )` sobre los juegos con horas.

### 3.4 Puntuación de los pendientes

Para cada juego del backlog en `pendiente`:

```
sim     = cos(P, v(juego))
quality = (positivas + 0,75·50) / (total + 50)     ← media bayesiana con prior del 75 %
score   = 0,7·sim + 0,3·quality
```

- La **media bayesiana** hace que un juego con 4 reseñas al 100 % no adelante a
  uno con 100 000 al 95 %. Sin reseñas se queda en 0,75.
- **Ancla («porque jugaste X»)**: el juego jugado que maximiza
  `cos(v(jugado), v(juego)) × ln(1 + horas_jugado)`. Quedan fuera los marcados
  como `abandonado` o `descartado`: no tendría sentido recomendar algo «porque
  jugaste» un juego que no te gustó. Se muestran los 2 tags compartidos de más
  peso conjunto.
- Se guarda `played_hours` para que el recomendador pueda excluir lo ya empezado.

### 3.5 Recomendación (`recommender.py`)

**Candidatos.** Juegos en `pendiente`, con puntuación y con **menos de 2 h
jugadas**. El backlog nació con todo en «pendiente», así que más de 100 juegos
muy jugados siguen ahí y no deben salir como novedad. `/repasar` sirve para
clasificarlos.

**¿Casa un término con un juego?** La función `tag_share(juego, término)` busca
el término al principio de palabra, sin tildes ni mayúsculas. «rogue» casa con
«Roguelike de acción» y «rol» no casa con «Control». Devuelve cuánto pesa ese
tag respecto al principal del juego (0 a 1). Un género de la tienda que casa
cuenta como 0,5. Un término **casa** si `tag_share ≥ 0,25`, es decir, si es un
rasgo relevante del juego y no un tag residual.

**Filtros:**

| Filtro | Regla |
|---|---|
| `max_hours` | Duración total en HLTB ≤ máximo. Si la duración es desconocida, no pasa. Los juegos **solo multijugador** (sin la categoría «Un jugador») tampoco pasan, porque su duración en HLTB no significa nada. |
| `include_tags` | Casa al menos uno |
| `exclude_tags` | No casa ninguno |
| `min_positive`, `min_reviews` | Umbrales sobre las reseñas |
| `appids` | Solo esos juegos. El texto libre lo usa para «de la biblioteca familiar» o «de los míos» |
| `deck` | `jugable`: categoría ≥ 2 (jugables y verificados). `verificado`: solo 3. Los juegos sin probar no pasan |

**Orden:**

| Caso | Clave de orden (de mayor a menor) |
|---|---|
| Sin tags ni referencia | `score` |
| Con tags pedidos | `(nº de tags que casa, 0,5·score + 0,5·relevancia)`. Primero los que cumplen más tags; dentro de cada grupo, una mezcla de gusto y encaje. |
| «Parecido a X» | `base = 0,7·cos(v(X), v(juego)) + 0,3·score`, con vectores IDF |
| «Parecido a X» con tags | `0,85·base + 0,15·relevancia`. Manda la similitud con X y los tags solo filtran y matizan. |

`relevancia` es la media de `tag_share` de los términos pedidos, contando 0 los
que no llegan a 0,25.

**Orden explícito** (`sort`). «El mejor valorado» ordena por la calidad
bayesiana y «lo más corto» por la duración en HLTB, con las desconocidas al
final. Si además hay tags o «parecido a X», primero se eligen los 15 más
relevantes y solo esos se reordenan. Así, «¿y más cortos?» tras «algo como
Hades» devuelve roguelikes cortos y no el juego más corto de la biblioteca.

**Variedad.** No se repite el mismo ancla («porque jugaste X» dos veces) hasta
agotar las alternativas. Con «parecido a» no se aplica, porque el motivo ya es
el juego de referencia.

**Filas de `/top`.** «Para ti», «Sesión corta (≤ 5 h)» y «Joyas valoradas
(≥ 90 %, ≥ 500 reseñas)». Cada fila excluye lo que ya salió en las anteriores.

**Preferencia de Steam Deck.** Si el usuario la plantea como norma («ya sabes
que tienen que ir en la Deck», «a partir de ahora»), se guarda en
`data/prefs.json` y se aplica a todo: texto libre, `/top`, `/recomienda` y
`/parecidos`. Una mención puntual («hoy estoy en el PC») solo cambia esa
petición. «Olvida lo de la Deck» la borra. Con la preferencia activa, `/top`
lo dice en la primera línea.

### 3.6 Texto libre con Claude (`llm.py`)

Se hace una llamada de **parseo** con `tool_choice: any`, que obliga a usar una
de las nueve herramientas y no a contestar en prosa:

| Herramienta | Cuándo | Resultado |
|---|---|---|
| `set_filters` | Qué jugar, géneros, duración, «parecido a X», origen (`source`), orden (`sort`), Steam Deck (`deck`, y `remember` si es norma) | `Request(kind="recommend", filters, game=X, source, deck, remember)` |
| `game_info` | Pregunta por uno o varios juegos concretos, los tenga o no, también «¿me conviene el X?» | una ficha por juego (hasta 5); si no está en la biblioteca, la de su lista de deseos; si es uno solo y tampoco, la de la tienda con su encaje (3.11) |
| `review_games` | «Repasemos los de Sherlock Holmes» | repaso con botones, filtrado por nombre |
| `recent_games` | Qué ha llegado a la biblioteca hace poco | lista por fecha de adquisición |
| `mark_games` | «Me he pasado X», «Y me aburre», «márcalos» | cambios de estado que se confirman con un botón |
| `last_results` | «¿Esos los tengo?», «¿cuánto duran?» | origen, duración y horas de lo último mostrado |
| `game_status` | «Dame sus estados», «¿cómo tengo los de Sherlock?» | estado de los juegos de un nombre o saga; sin nombre (o si no casa), los últimos mostrados o tocados con botones |
| `wishlist_info` | «¿Qué tengo apuntado?», «¿qué me sale pronto?» (`upcoming`) | la lista de deseos, lo que está por salir primero |
| `bot_help` | Saludos, «qué puedes hacer», «cuánto llevo gastado», o algo que el bot no puede saber (`limites`: lo instalado en la Deck, espacio, logros, amigos, precios, noticias y rumores) | la ayuda, `/coste` o qué puede y qué no puede ver |

- **Contexto.** El prompt de sistema incluye **todos** los tags conocidos (331),
  para que el modelo copie nombres reales y no los invente. El mensaje del
  usuario va acompañado de los 3 últimos turnos, cada uno con los juegos que
  mostró el bot. Con eso se resuelven «¿y de estrategia?», «los dos últimos» o
  «fecha de compra me refiero». Los botones también dejan rastro: al terminar un
  repaso o confirmar un marcado, el turno se guarda con los juegos afectados.
- **Validación de lo que devuelve.** Los tags que no casan con la lista
  conocida se descartan. `limit` se acota a 1-5, `recent` a 1-20 y
  `min_positive` a 0-1. Los estados deben ser válidos y se admiten como mucho 5
  marcas, porque el `callback_data` de Telegram tiene un límite de 64 bytes:
  `marks:350640=t,1949030=t,…`.
- **Resolución de nombres.** Lo que nombra el modelo se busca primero entre los
  juegos que se acaban de mostrar (nombre exacto o contenido), después en todo
  el backlog y, si no está, en la lista de deseos: de ahí sale la ficha de un
  juego que todavía no tiene.
- **Intro.** Una segunda llamada con `effort: low` escribe 1-2 frases sobre la
  lista ya elegida. Recibe la duración, los tags, la compatibilidad con Steam
  Deck y si está en acceso anticipado de cada juego, con la orden de no afirmar
  nada que no esté ahí (antes llegó a decir «se pueden jugar en Steam Deck» sin
  tener el dato). Se le quitan las viñetas si intenta repetir la lista.
- **Confirmación.** Cambiar estados siempre pide confirmación con un botón. El
  LLM propone y el usuario confirma.

### 3.7 Búsqueda de nombres

Se aplica en orden y se para en el primer paso que encuentra algo:

1. Coincidencia exacta, sin tildes ni mayúsculas.
2. Subcadena: «hades» encuentra Hades y Hades II.
3. **Por palabras**: cada palabra de 3 o más letras de la consulta se parece
   (difflib ≥ 0,8) a alguna del nombre. «chapters one» encuentra «Sherlock
   Holmes Chapter One» y «devils daughter» encuentra «The Devil's Daughter».
4. Parecido del nombre completo (difflib ≥ 0,6).

En el paso 4 no cuentan los artículos ni las preposiciones (`the`, `of`, `el`,
`de`…): el «The» compartido hacía que «The Expanse» se pareciera a The Ascent,
a The Cave y a The Spatials.

Al pedir una ficha se busca en dos sitios, con dos reglas (`_lookup`): **lo
exacto manda sobre lo difuso** (pasos 1-2 antes que 3-4) y **la biblioteca
sobre la lista de deseos**. Es decir: biblioteca exacta → deseos exacta →
biblioteca difusa → deseos difusa. Así «¿cuándo sale el nuevo de The Expanse?»
llega a la lista de deseos aunque el paso 4 le vea un parecido con algo del
backlog, y «football champions» (apuntado) no se convierte en el «Football,
Tactics & Glory» que ya tiene. En el texto libre, antes de todo eso manda lo
que el bot acaba de mostrar.

Con un solo juego en el texto libre hay un tercer sitio, **la tienda** (3.11),
y el paso 4 deja de bastar: «Hollow Knight Silksong» se parece un 74 % a
«Hollow Knight», que sí tiene. Si solo casa por el paso 4, se mira antes la
tienda; si allí no está o no contesta, vale el parecido de siempre, y si la
tienda da un juego que tiene con otro nombre, sale su ficha.

### 3.8 Repaso (`/repasar`)

- **Qué entra.** Juegos en `pendiente` con 2 h o más jugadas. Primero los
  jugados más recientemente, que son los más fáciles de recordar; en caso de
  empate, los de más horas. Con un nombre o saga (`/repasar sherlock holmes` o
  la herramienta `review_games`) entran todos los pendientes que casen,
  empezados o no.
- **Cómo se clasifican.** Cada botón (Terminado, Jugando, Abandonado,
  Descartado, Saltar) escribe en local y pasa al siguiente editando el mismo
  mensaje.
- **Cuándo se sube.** Hay un **único commit** al pulsar Parar o al acabar, en
  vez de uno por botón. Si se deja a medias, lo sube el job diario.
- **Dobles toques.** Un segundo toque sobre un juego ya atendido no cambia nada,
  y un botón de un repaso ya terminado responde «Este repaso ya terminó». Al
  acabar se listan los cambios. Si al pedir un repaso por nombre no queda nada
  pendiente, se muestra cómo están esos juegos.
- **Perfil.** Al terminar se llama a `taste.refresh()`, y el perfil incorpora
  los nuevos estados en ese momento.

### 3.9 Imágenes y presentación

**En el bot (`bot.deliver`, `bot.replace`).** Cada `Reply` puede llevar
`photos`, que son pares (URL, pie). Telegram descarga las imágenes de la CDN de
Steam, así que el bot no guarda nada:

| Respuesta | Cómo se ve |
|---|---|
| Recomendaciones, `/top`, `/parecidos` | álbum con la cabecera de cada juego («1. Nombre» de pie, hasta 10) y debajo la lista con motivos y enlaces |
| Ficha de un juego (`/juego`) | la cabecera con la ficha como pie, en un solo mensaje (si cabe en 1 024 caracteres) |
| Varias fichas | álbum y, debajo, las fichas |
| Repaso | la cabecera del juego con la ficha y los botones; al pulsar, la foto se cambia en el mismo mensaje (`edit_media`) |
| Estados y cambios | emoji por estado: ⏳ pendiente · 🎮 jugando · ✅ terminado · 💤 abandonado · 🚫 descartado |
| Steam Deck y salida | en las listas, «Deck ✅» (verificado), «Deck 🟡» (jugable) o «Deck ⛔», y «acceso anticipado»; en la ficha, «En acceso anticipado desde …» o «Salió el …» y «Steam Deck: …» |

Si Telegram rechaza una imagen, se envía solo el texto: las imágenes adornan,
nunca impiden responder. Si un botón cambia el tipo de mensaje (de foto a
texto al acabar un repaso), el mensaje se borra y se envía de nuevo.

**Para la web.** `src/images.py` descarga a `data/images/<appid>/<tipo>.jpg`
las que falten, por defecto `header`, `portrait` e `icon`, desde el job diario
y a una cada 0,2 s. La web puede servirlas en local, sin depender de la CDN ni
filtrar a Steam qué juegos se miran. Uso previsto de cada tipo:

| Tipo | Uso en la web |
|---|---|
| `portrait` 600×900 | rejilla del backlog, como la biblioteca de Steam |
| `header` 460×215 | tarjetas de recomendación y resultados |
| `hero` 1920×620 | fondo de la ficha de un juego |
| `capsule` 616×353 | destacados («Para ti») |
| `icon` 32×32 | listas compactas, historial y repaso |

Las imágenes son de Steam y de cada editora. Se usan para mostrar tu propia
biblioteca y viven en `data/` (ignorado), nunca en el repositorio público.

### 3.10 Control de costes (`usage.py`)

- **Coste por llamada**, a partir de su `usage` real:

  ```
  coste = (in·p_in + out·p_out + cache_read·p_in·0,1 + cache_5m·p_in·1,25 + cache_1h·p_in·2) / 10⁶
  ```

  Para Haiku 5.5, `p_in = 0,10 $` y `p_out = 0,50 $` por millón de tokens. Si
  el prompt supera los 100 000 tokens, se aplica la tarifa larga (0,50 $ y
  2,50 $).
- **Modelos sin precio.** Solo tienen precio los modelos de la tabla. Una
  llamada con otro modelo se cuenta como «sin precio» y no se estima.
- **Presupuesto.** `LLM_MONTHLY_BUDGET_USD` vale 1 $ por defecto; 0 significa
  sin tope. Al 80 % se avisa en el log. Al 100 % (`BudgetExceeded`) no se llama
  a la API hasta el mes siguiente y el bot responde sin IA.
- **Consumo de referencia:** unas 2 700 tokens de entrada por llamada, sobre
  todo por la lista de tags, y unos 0,0035 $ por cada 10 llamadas.

### 3.11 «¿Me conviene?» de un juego que no tienes (#14)

Cuando el texto libre pregunta por **un** juego que no está ni en la
biblioteca ni en la lista de deseos («¿me conviene el Conan Exiles?»):

1. **Buscarlo** (`outside.find`): `storesearch` de la tienda, sin clave y en
   español, y `GetItems` de los 5 primeros resultados. Son 2 peticiones.
   `IStoreQueryService` no sirve: sin clave ignora el término y devuelve el
   catálogo entero. `ISteamApps/GetAppList`, que habría permitido buscar en
   local, está retirado (404). La búsqueda mezcla el juego con sus DLC y su
   beta, así que se descartan los DLC (`type` 4 o `parent_appid` en `GetItems`)
   y las betas, demos o bandas sonoras que no se pidan. Gana el nombre exacto;
   si no, el primero de la tienda que lleve la mitad de las palabras pedidas.
   Sin parecido no hay ficha: mejor «no lo encuentro» que hablar de otro juego.
2. **Valorarlo** (`taste.assess_outside`, determinista): el perfil se calcula
   igual que en 3.3, con las horas leídas **sin escribir** la caché
   (`read_playtime`).
   - `fit`: su parecido con el perfil frente al de los pendientes de
     `scores.json`. «Bien» si supera a dos de cada tres, «poco» si no llega a
     uno de cada tres y «a medias» entre medias.
   - `matching`: sus tags que más pesan en el perfil.
   - `foreign`: sus 5 tags principales que pesan menos de 0,02 en el perfil.
   - El «porque jugaste X» se calcula igual que en 3.4 (nunca sale algo
     abandonado o descartado).
   - `multiplayer`: un tag de multijugador entre los 10 principales y por
     delante de «Un jugador».
3. **Contarlo** (`llm.write_verdict`): una frase de 30 palabras como mucho, que
   recibe solo esos datos. No cambia el encaje, no añade datos (ni horas, ni
   consejos de compra, ni precios) y no repite la ficha, que va debajo.

Si es multijugador, la ficha lo avisa siempre, sin depender del LLM: de eso el
bot sabe poco, porque las horas no dicen con quién ni cómo juegas. La ficha
lleva además reseñas, salida, Steam Deck, tags e imagen. Comprobado contra la
tienda y Haiku reales: Conan Exiles Enhanced encaja bien (se parece a Rust,
avisa de multijugador), Hollow Knight: Silksong a medias y Tetris Effect:
Connected poco. Football Manager 2024 no se encuentra: en la tienda ya solo
queda su editor, que es un DLC.

---

## 4. Fallos y degradación

| Fallo | Comportamiento |
|---|---|
| Caduca el token de la familiar (401) | El export conserva del export anterior los juegos compartidos y las fechas de compra, que solo da esa API. Las horas de los compartidos se quedan como estaban hasta renovar el token. `notify.py` avisa por Telegram con las instrucciones para renovarlo |
| Caduca el `STEAM_REFRESH_TOKEN` (cada pocos meses) | Si hay `STEAM_WEBAPI_TOKEN` se usa ese y el aviso dice que el refresh token caducó, con la fecha, y hay que renovarlo; si no, se degrada como en la fila anterior. El aviso lleva la cookie que hay que copiar, no el token manual |
| Falla el `STEAM_REFRESH_TOKEN` aunque su fecha diga que vale | El export guarda la fecha (`refresh_expiry`) y adónde llevó Steam (URL sin query y título de la página). El aviso no dice «Caducó»: dice hasta cuándo vale, que Steam la ha rechazado (por un cierre de sesión, o porque Steam cambió algo, como el 8 de diciembre de 2026) y que se compruebe con `ops/steam_refresh_token.py` |
| Falla la familiar con el token recién renovado | El aviso dice que el token está bien y que no hay que tocar nada: se reintenta mañana |
| Una imagen no carga en Telegram | Se envía la respuesta sin imágenes |
| Una fuente del enriquecimiento cae o devuelve 429 | La fuente queda en `missing` y se reintenta al día siguiente |
| Falla la lista de deseos, o el perfil deja de compartirla | El job sigue (`\|\| echo` en `daily.sh`) y se conserva `wishlist.json` de ayer. Si Steam responde una lista vacía, `/deseos` explica que hay que poner «Detalles de juegos» en Público |
| Un juego de la lista de deseos sin ficha en la tienda (retirado, otra región) | Se guarda igual, con el appid y sin nombre: no desaparece de la lista |
| Claude no responde, no hay clave o se agota el presupuesto | Recomendaciones «Para ti» con un aviso. Los comandos con `/` no se ven afectados |
| Falla solo la intro | Se envía la lista sin la frase |
| Falla el veredicto de un juego de fuera | Se envía su ficha sin la frase |
| La tienda no contesta al buscar un juego que no tienes | «No lo encuentro… y la tienda de Steam no me ha contestado»; si se parecía a algo tuyo, sale eso |
| Falla el push a GitHub | El cambio se queda en local («queda en local») y lo sube el siguiente `git_sync` |
| Cortes de red con Telegram | Una línea de aviso en el log; la librería reintenta sola |
| Doble toque en un botón | No se repite el cambio; se ignora el `BadRequest: message is not modified` |
| Falla el recálculo del perfil tras marcar | El marcado se completa igualmente; el log guarda la traza y el job diario lo recalcula |

---

## 5. Seguridad y privacidad

- El repositorio es **público**: en git solo está `backlog.csv`. El
  `.gitignore` ignora `*.json` y `*.csv` salvo `backlog.csv` y las fixtures de
  tests.
- Los SteamIDs de los dueños solo existen en `data/raw/`. `read_library()` los
  excluye a propósito de la vista que usa el bot.
- Los `TELEGRAM_*`, `ANTHROPIC_API_KEY` y `STEAM_*` van en `.env`, incluido el
  `STEAM_REFRESH_TOKEN`, que da acceso a la cuenta de Steam durante meses:
  `ops/steam_refresh_token.py` lo pide sin eco y no lo imprime. El logger de
  `httpx` se sube a WARNING porque las URLs de Telegram llevan el token del bot.
- El bot solo responde a `TELEGRAM_ALLOWED_CHAT_ID`, tanto a mensajes como a
  botones. Sin ese valor arranca en modo configuración y no responde a nadie.

---

## 6. Pruebas

`pytest` (unos 290 tests) sin red:

- **Fuentes:** respuestas grabadas en `tests/fixtures/`. Las de la lista de
  deseos son respuestas **reales** de `GetItems` con varios appids a la vez:
  una con un juego que existe y otro que no, y otra con los tres casos de lo que
  aún no ha salido (fecha al mes, «Próximamente» y «Por confirmarse»), para fijar
  cómo se lee la precisión de la fecha. Las de los juegos de fuera también son
  reales: la búsqueda de «conan exiles» y `GetItems` del juego, un DLC y la beta.
- **LLM:** un cliente falso que devuelve llamadas a herramientas. Se comprueban
  las herramientas enviadas, el contexto, la validación y el registro de uso.
- **Comandos y texto libre:** un `Store` en memoria y un módulo `llm` falso.
- **Bot:** registro de handlers, filtros de chat, botones, memoria, gestión de
  errores, y envío y edición de fotos, con `Update` sintéticos y un bot falso.
- **Escrituras:** `backlog.csv` en `tmp_path`, con un `sync` y un `refresh`
  inyectados para que ningún test toque git ni los datos reales.
- **Export:** `main()` corre con `RAW_DIR` en `tmp_path` y las llamadas a Steam
  inyectadas, para comprobar que el token del día sale de la cookie (entera y
  codificada) y que `export_status.json` dice de dónde vino. El canje contra
  Steam no se prueba en `pytest` (no hay red), pero **sí está comprobado contra
  la API real** desde el Mac: en noviembre de 2026 devolvió el `webapi_token` y
  leyó 399 apps de la familia; el 8 de diciembre, ya con `steamLoginSecure`,
  400. `ops/steam_refresh_token.py` repite esa comprobación cuando haga
  falta.

La calidad de las recomendaciones se revisa con conversaciones reales. El log
del bot registra cada mensaje, la petición que extrajo Claude y los juegos
devueltos. Además se pasa una batería de frases típicas («dame sus estados»,
«¿y más cortos?», «de la biblioteca familiar», «hola»…) contra Haiku real
antes de cada entrega.

---

## 7. Limitaciones conocidas y siguientes pasos

- Un `/marcar` justo mientras corre el job de las 06:00 puede perderse.
- El token de la biblioteca familiar se renueva solo con `STEAM_REFRESH_TOKEN`
  (ver 3.1), pero la cookie hay que renovarla a mano cuando caduque, cada varios
  meses (el bot avisa). Queda pendiente avisar unos días **antes** de que
  caduque en vez de el día que falla: la fecha ya se lee del JWT, solo falta
  compararla en `notify.py`.
- La vía web depende de cosas no documentadas: `jwt/refresh`, que deje
  `steamLoginSecure` en la tienda y que Steam no pida verificación de navegador.
  Ya cambió una vez (diciembre de 2026, ver 3.1). Si vuelve a fallar, el
  `STEAM_WEBAPI_TOKEN` manual (la cookie `steamLoginSecure` de un día) sigue
  siendo el plan B, y el aviso de Telegram lo explica.
- La lista de deseos solo se lee si «Detalles de juegos» del perfil está en
  Público; con el perfil cerrado Steam responde una lista vacía y no hay forma
  de distinguirlo de no tener nada apuntado (se avisa de las dos cosas a la vez).
  Por lo demás está **comprobado en producción** desde el 1 de diciembre de 2026:
  `GetWishlist` devuelve los juegos y `/deseos` los enseña con la fecha que da
  Steam («sale en 2027», «Por confirmarse», «Próximamente»).
- Nadie avisa cuando sale un juego de la lista de deseos: hay que preguntar
  («¿qué me sale pronto?») o mirar `/deseos`. El dato ya está en
  `wishlist.json`, así que el aviso sería cosa de `notify.py`.
- «¿Me conviene?» de un juego que no tienes (3.11): solo desde el texto libre y
  con **un** juego. `/juego` no busca en la tienda, y si se piden varias fichas,
  los que no tiene siguen en «no lo encuentro». Ni precio ni «¿me lo compro?»:
  el bot no tiene esos datos. En multijugador avisa de que sabe poco, en vez de
  valorarlo de otra manera. `storesearch` es otra fuente no oficial. Probado
  contra la tienda y Haiku reales, pero **aún no en el bot del Mac**.
- La memoria de la conversación vive en RAM y se pierde al reiniciar el bot.
- Las opiniones («me gustan») no se guardan como tales: solo influyen a través
  del estado. Podrían guardarse en la columna `notas`.
- Steam no expone qué hay instalado en cada equipo ni en la Deck: el bot lo
  explica en vez de inventarlo.
- Las duraciones de HLTB faltan en algunos juegos (aparecen como «? h») y esos
  juegos no pasan el filtro de duración.
- Una interfaz web reutilizaría `commands`, `recommender`, `taste` e `images` sin
  cambios. Las imágenes ya están en caché local (ver 3.9).
