# Aula Virtual UCSP para Claude Code (MCP)

Servidor [MCP](https://modelcontextprotocol.io) que conecta **Claude Code** con el **Aula Virtual
(Moodle) de la Universidad Católica San Pablo** — [virtual.ucsp.edu.pe](https://virtual.ucsp.edu.pe) —
usando tu propia cuenta de estudiante.

> **Proyecto no oficial.** No está afiliado ni respaldado por la UCSP. Solo **lee** información
> (no entrega tareas, no publica en foros, no envía mensajes). Usa el mismo servicio web que la
> app oficial de Moodle para celulares.

## Qué puedes pedirle a Claude

- *"¿Qué tengo que entregar esta semana?"*
- *"Resume los últimos anuncios de mis cursos."*
- *"¿Cuánto saqué en el parcial de Cálculo? ¿Cuál es mi promedio?"*
- *"Descarga el sílabo de Antropología y dime cómo se evalúa el curso."*
- *"¿Ya entregué la práctica 3? ¿Qué comentó el profesor?"*
- *"Busca en mis cursos el material de la semana 5."*

## Herramientas

| Herramienta | Para qué sirve |
|---|---|
| `ver_perfil` | Con qué cuenta estás conectado. |
| `listar_cursos` | Tus cursos (en curso, pasados, futuros o todos) con su id. |
| `ver_contenido_curso` | Secciones/semanas con actividades, archivos y enlaces. |
| `buscar_material` | Busca por texto en tus cursos (sin importar tildes). |
| `proximas_entregas` | Pendientes de la línea de tiempo (tareas, cuestionarios…). |
| `ver_calendario` | Eventos del calendario (exámenes, clases, fechas). |
| `listar_tareas` | Tareas con fecha límite y enunciado; opcionalmente si ya entregaste. |
| `ver_tarea` | Estado de tu entrega, nota y comentarios del profesor. |
| `ver_calificaciones` | Nota de cada curso o detalle por evaluación. |
| `ver_anuncios` | Últimos avisos de los profesores. |
| `listar_foros` / `ver_foro` / `ver_discusion` | Foros y sus mensajes. |
| `listar_cuestionarios` | Cuestionarios con apertura, cierre, tiempo e intentos. |
| `ver_notificaciones` | Notificaciones recientes del aula virtual. |
| `descargar_archivo` | Descarga un archivo (PDF, Word, PPT…) a tu computadora para que Claude lo lea. |

Todas las fechas se muestran en hora de Perú.

## Requisitos

- [Claude Code](https://code.claude.com/docs) instalado.
- [Git](https://git-scm.com/downloads).
- [uv](https://docs.astral.sh/uv/) (instala Python automáticamente):
  - **Windows** (PowerShell):
    ```powershell
    powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    ```
  - **macOS / Linux**:
    ```bash
    curl -LsSf https://astral.sh/uv/install.sh | sh
    ```
  Cierra y vuelve a abrir la terminal después de instalar uv.

## Instalación

### 1. Descarga el proyecto

```bash
git clone https://github.com/diegosucasacacohata-wq/ucsp-aula-virtual-mcp.git
```

```bash
cd ucsp-aula-virtual-mcp
```

### 2. Inicia sesión en el aula virtual

```bash
uv run ucsp-mcp login
```

Elige el método **1 (Cuenta SanPabloMail / Google)**, que es el que usan casi todos los estudiantes:

1. Se abre el aula virtual en tu navegador: entra con el botón **SanPabloMail**.
2. Ya dentro, pulsa **F12** para abrir las herramientas de desarrollador:
   - **Chrome / Edge:** pestaña *Application* (Aplicación) → *Cookies* → `https://virtual.ucsp.edu.pe`
   - **Firefox:** pestaña *Storage* (Almacenamiento) → *Cookies* → `https://virtual.ucsp.edu.pe`
3. Copia el valor (*Value*) de la cookie **`MoodleSession`** y pégalo en la terminal
   (no se verá nada al pegar; en Windows, si Ctrl+V no funciona, usa clic derecho).

El programa usa esa sesión una sola vez para pedirle a Moodle un *token* (el mismo que recibe
la app móvil) y lo guarda en tu computadora. La cookie no se guarda.

Otros métodos: `--metodo contrasena` (solo si tu cuenta tiene contraseña propia de Moodle),
`--metodo enlace` (copiar el enlace `moodlemobile://token=…` desde la pestaña *Network*) o
`--metodo token`.

Al terminar, el comando te muestra la línea exacta para el paso 3.

### 3. Agrégalo a Claude Code

Desde la carpeta del proyecto, ejecuta lo que te mostró el login. Es algo así (con tu ruta):

```bash
claude mcp add ucsp --scope user -- uv run --directory "/ruta/a/ucsp-aula-virtual-mcp" ucsp-mcp
```

En Windows la ruta se ve como `"C:\Users\TuUsuario\ucsp-aula-virtual-mcp"`.

### 4. Pruébalo

Abre Claude Code, escribe `/mcp` y verifica que `ucsp` aparece como conectado. Luego pregunta,
por ejemplo: *"¿Qué tengo pendiente en el aula virtual?"*

### Actualizar

```bash
git pull
```

## Comandos

| Comando | Qué hace |
|---|---|
| `uv run ucsp-mcp login` | Conecta tu cuenta y guarda el token. |
| `uv run ucsp-mcp estado` | Comprueba que el token guardado sigue funcionando. |
| `uv run ucsp-mcp logout` | Borra el token de tu computadora. |
| `uv run ucsp-mcp` | Inicia el servidor MCP (lo hace Claude Code, no tú). |

## Configuración opcional (variables de entorno)

| Variable | Uso |
|---|---|
| `UCSP_MOODLE_URL` | Otro Moodle (por defecto `https://virtual.ucsp.edu.pe`). |
| `UCSP_MOODLE_TOKEN` | Usar este token en vez del guardado. |
| `UCSP_MOODLE_USERNAME` / `UCSP_MOODLE_PASSWORD` | Login automático con usuario y contraseña de Moodle (cuentas manuales). |
| `UCSP_DOWNLOAD_DIR` | Carpeta de descargas (por defecto `~/Descargas/UCSP` o `~/Downloads/UCSP`). |

Se pasan a Claude Code con `-e`, por ejemplo:
`claude mcp add ucsp --scope user -e UCSP_DOWNLOAD_DIR="D:\UCSP" -- uv run --directory "…" ucsp-mcp`

## Seguridad y privacidad

- El token se guarda en `%APPDATA%\ucsp-mcp\config.json` (Windows) o `~/.config/ucsp-mcp/config.json`
  (macOS/Linux), con permisos solo para tu usuario. **Trátalo como una contraseña**: con él se
  puede entrar a tu cuenta del aula virtual desde la app de Moodle.
- El servidor solo se conecta a `virtual.ucsp.edu.pe` y nunca envía el token a otro sitio
  (las descargas de otros dominios se rechazan).
- Lo que las herramientas leen (cursos, notas, anuncios…) pasa a la conversación con Claude,
  igual que cualquier archivo que Claude Code lee.
- Si crees que tu token se filtró, ejecuta `uv run ucsp-mcp logout` y, si tu aula virtual muestra
  la opción *Preferencias → Claves de seguridad*, reinicia ahí la clave de la app móvil.
- Respeta las normas de integridad académica de la UCSP.

## Problemas comunes

- **"La sesión del aula virtual expiró o el token no es válido"**: vuelve a ejecutar
  `uv run ucsp-mcp login`. No hace falta reiniciar Claude Code.
- **"Moodle no reconoció la sesión"** al hacer login: la cookie caducó o se copió incompleta.
  Recarga el aula virtual en el navegador y copia de nuevo `MoodleSession`.
- **`/mcp` muestra `ucsp` con error**: revisa que `uv` funcione en una terminal nueva (`uv --version`)
  y que la ruta de `--directory` sea la carpeta del proyecto.
- **No aparecen cursos "en curso"**: pide los cursos con el filtro "todos".

## Desarrollo

```bash
uv run --group dev pytest
```

El código está en `src/ucsp_mcp/`: `moodle.py` (cliente de la API REST de Moodle), `auth.py`
(obtención del token), `server.py` (herramientas MCP) y `cli.py` (comandos).
