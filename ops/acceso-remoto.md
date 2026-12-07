# Acceso remoto al Mac mini

Para no tener que sentarse delante del Mac. Las tareas pendientes se parten en
dos, y conviene no mezclarlas:

| Lo que hay que hacer | Con qué se resuelve |
|---|---|
| Ejecutar algo, editar un fichero, leer un log | **Terminal** (§2) |
| Copiar la cookie de Steam de DevTools, cualquier cosa de ratón | **Pantalla** (§3), o un navegador de escritorio donde estés |
| Que estas tareas las haga Claude en vez de tú | **Remote Control** (§5) |

> **Las secciones 1-5 no son de este repo:** valen para cualquier cosa que corra
> en el Mac mini. Si acaban documentadas en otro sitio (el Command Center), este
> fichero se queda solo con la §6 y un enlace. La §6 sí es de `steam-backlog`.

> **Sin probar.** Esto está escrito desde la sesión de Claude, que no tiene Mac:
> los pasos vienen de cómo está montado el repo, no de haberlos ejecutado. Lo
> único comprobado aquí es el comportamiento de `ops/steam_refresh_token.py`
> (§6.1). Corrige lo que no cuadre la primera vez que lo sigas.

---

## 1. Tailscale (una vez)

Red privada entre tus dispositivos, sobre WireGuard. Todos salen hacia fuera, así
que **no hay que abrir ningún puerto en el router** ni exponer el Mac a internet:
se mantiene lo que dice `docs/arquitectura.md`, que el Mac no acepta conexiones
entrantes desde internet. Gratis de sobra para uso personal.

1. Instálalo en el Mac mini y en el móvil o el portátil, con la misma cuenta:
   `brew install --cask tailscale` o desde <https://tailscale.com/download>.
2. Inicia sesión en los dos y deja **MagicDNS** activado (viene así), para poder
   escribir `mac-mini` en vez de la IP `100.x.y.z`.
3. Comprueba desde el móvil que responde: `ping mac-mini`.

Hay dos versiones para macOS (App Store y autónoma) y el binario de línea de
comandos no está en el `PATH` por defecto. Si lo quieres a mano:

```bash
echo "alias tailscale='/Applications/Tailscale.app/Contents/MacOS/Tailscale'" >> ~/.zshrc
```

## 2. Terminal: SSH y mosh

En el Mac: **Ajustes del Sistema → General → Compartir → Sesión remota**. Es el
SSH de toda la vida de macOS.

```bash
ssh <usuario>@mac-mini          # desde cualquier dispositivo del tailnet
```

Desde el móvil, con **Blink** o **Termius**: genera la clave en la app y pega la
pública en `~/.ssh/authorized_keys` del Mac.

SSH a secas por el móvil, con la red yendo y viniendo, es un suplicio. **mosh**
lo arregla: sobrevive a cambios de red y a bloquear la pantalla.

```bash
brew install mosh               # en el Mac
mosh <usuario>@mac-mini         # desde el cliente
```

Ten en cuenta que «Sesión remota» escucha en **todas** las interfaces, también la
red de casa, no solo en la de Tailscale. A internet no llega, porque el router no
reenvía el puerto, pero si quieres cerrarlo del todo a la red local se hace con
`ListenAddress` en `/etc/ssh/sshd_config` o con el cortafuegos de macOS.

## 3. Pantalla: para lo que no es terminal

Hay cosas que no se resuelven en una consola, y la principal es **sacar la cookie
de Steam de DevTools** (§6.1). En el mismo panel de Compartir, activa **Compartir
Pantalla**, y desde el tailnet:

```
vnc://mac-mini
```

Desde un Mac, con la app Compartir Pantalla o `Finder → Ir → Conectarse al
servidor`. Desde iPad o iPhone hace falta un cliente VNC (Screens, Jump Desktop).

**Desde el iPhone no intentes lo de la cookie por terminal:** Safari en iOS no
tiene DevTools. O compartes pantalla, o lo haces en un navegador de escritorio
donde estés y traes la cookie al Mac por SSH.

## 4. Que el Mac no se duerma

Si duerme, no responde ni a SSH ni al job de las 06:00. En un mini enchufado:

```bash
sudo pmset -a sleep 0           # no dormir
sudo pmset -a womp 1            # despertar por red
pmset -g                        # comprobar cómo queda
```

## 5. Remote Control: que estas tareas las haga Claude

Las sesiones de Claude Code en la nube no ven el Mac, así que los hilos acaban en
«esto lo confirma la primera ejecución en el Mac». Con Remote Control dejan de
acabar así: Claude puede lanzar `scripts/daily.sh`, leer `data/logs/daily.log` o
probar `src/wishlist.py` con el `STEAM_ID` de verdad.

En la app de escritorio de Claude: **Ajustes → Claude Code → Remote Control**, y
comparte la carpeta del repo. El Mac tiene que estar encendido y con la app
abierta para que responda.

Lo que estás concediendo: la sesión puede **ejecutar comandos dentro de esa
carpeta**. Está acotado a la carpeta que compartas, pero el `.env` del repo vive
ahí dentro.

---

## 6. Recetas de este repo

Todas empiezan igual:

```bash
ssh <usuario>@mac-mini && cd ~/steam-backlog     # ajusta la ruta
```

### 6.1 Renovar el `STEAM_REFRESH_TOKEN`

La parte que **no** se puede hacer por terminal: la cookie sale de DevTools, con
la sesión de Steam iniciada en un navegador. Da igual en qué máquina sea: la
cookie es de tu cuenta, no del Mac. En `login.steampowered.com/jwt/refresh` →
DevTools (⌥⌘I) → Application → Cookies → origen `login.steampowered.com` →
`steamRefresh_steam`, el valor **entero**, con el `<steamid>%7C%7C` de delante.
En `store.` y en `help.` esa cookie no está (lo que hay allí es
`steamLoginSecure`, que se le parece y no sirve).

Con la cookie en el portapapeles, por SSH:

```bash
# 1. Probarla ANTES de tocar el .env: la pide en un prompt (getpass, no se ve
#    al escribir) y no queda en el historial del shell.
STEAM_REFRESH_TOKEN= .venv/bin/python ops/steam_refresh_token.py

# 2. Si acaba en ✓, ponerla en el .env. Con un editor, NO con «echo >>»:
#    así el valor no acaba en ~/.zsh_history.
nano .env                       # STEAM_REFRESH_TOKEN=<la cookie entera>

# 3. Rehacer el export y reiniciar el bot para que lea el .env nuevo.
scripts/daily.sh
launchctl kickstart -k gui/$(id -u)/com.steambacklog.bot
```

Sin el paso 1, `ops/steam_refresh_token.py` comprobaría la cookie **vieja** que
siga en el `.env`, que es justo la que ha caducado.

### 6.2 Lanzar el job a mano y ver qué pasó

```bash
scripts/daily.sh                            # el pipeline entero (~15 min la 1.ª vez)
tail -f data/logs/daily.log                 # el job diario
tail -f data/logs/bot.log                   # el bot
```

### 6.3 Comprobar la lista de deseos

```bash
.venv/bin/python src/wishlist.py
```

Si dice «0 juegos» y sí tienes cosas apuntadas, no es el código: Steam no comparte
la lista si «Detalles de juegos» del perfil no está en Público.

### 6.4 El bot

```bash
launchctl kickstart -k gui/$(id -u)/com.steambacklog.bot   # reiniciar (tras tocar .env)
launchctl print gui/$(id -u)/com.steambacklog.bot | head   # ¿está vivo?
ops/install_launchd.sh                                      # reinstalar los dos servicios
```

### 6.5 Traer cambios de GitHub

El job hace `pull --rebase` antes de empujar `backlog.csv`, así que lo que se
fusione en `main` llega solo en la siguiente ejecución. Para no esperar:

```bash
git pull --rebase && launchctl kickstart -k gui/$(id -u)/com.steambacklog.bot
```
