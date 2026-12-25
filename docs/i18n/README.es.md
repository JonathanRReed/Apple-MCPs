[English](../../README.md) | [简体中文](README.zh-CN.md) | [हिन्दी](README.hi.md) | Español | [العربية](README.ar.md)

> Traducción automática, aún sin revisar por una persona que hable español con fluidez. Si algo no coincide, prevalece el [README en inglés](../../README.md). `setup`, los mensajes de error y las demás guías están solo en inglés.

# Apple-MCPs

Servidores MCP que permiten que una app de IA use las apps de Apple de tu Mac. Un solo servidor ([Apple-Tools-MCP](../../Apple-Tools-MCP/README.md)) cubre diez apps. Funciona solo en macOS y se distribuye bajo la [licencia MIT](../../LICENSE).

## Cosas que puedes pedir

- "Busca una hora libre el jueves y prepara un borrador de respuesta a Maya para proponérsela."
- "¿Qué necesita mi atención esta mañana?"
- "Recuérdame a las cinco que llame al dentista."

## Instalación

Necesitas [uv](https://docs.astral.sh/uv/getting-started/installation/), las Xcode Command Line Tools (`xcode-select --install`) y Python 3.11 o posterior. Ejecuta este comando para conectar Claude Code, Codex, Claude Desktop o Cursor, o para mostrar el JSON que necesita otra app:

```bash
uvx apple-tools-mcp setup
```

`setup` pregunta cuánto acceso quieres dar, muestra el cambio antes de guardarlo y te guía por los permisos de macOS. Ofrece tres niveles de acceso:

- `read` permite que el asistente lea sin cambiar nada en tus apps.
- `drafts` le permite preparar borradores de correo y editar elementos, pero bloquea los atajos y el envío de correos y mensajes (aun así, puede eliminar correos, eventos y notas).
- `full` le permite enviar, cambiar y eliminar, y ejecutar cualquier atajo.

Si prefieres que te guíe tu app de IA, instala el plugin opcional y pide a la app de IA que configure Apple Tools. El plugin contiene una sola skill, para la configuración y los permisos. El servidor lo sigue conectando `setup`.

- Claude Code: `/plugin install apple-tools --marketplace JonathanRReed/Apple-MCPs`
- Codex: `codex plugin marketplace add JonathanRReed/Apple-MCPs` y después `codex plugin add apple-tools@apple-mcps`

<details>
<summary>Conectar a mano</summary>

```bash
claude mcp add --transport stdio --scope user apple-tools -- uvx apple-tools-mcp
codex mcp add apple-tools -- uvx apple-tools-mcp
```

```json
{
  "mcpServers": {
    "apple-tools": {
      "command": "uvx",
      "args": ["apple-tools-mcp"]
    }
  }
}
```

</details>

Para usar Claude Desktop sin terminal, descarga el paquete `.mcpb` desde [Releases](https://github.com/JonathanRReed/Apple-MCPs/releases), haz doble clic en él y ajusta las opciones en Settings > Extensions > Apple Tools > Configure. Usa el paquete `.mcpb` o `setup`, pero no ambos, porque cada herramienta aparecería dos veces.

Para actualizar más adelante, reinicia tu app de IA. Cuando sale una versión nueva, `uvx` la detecta por sí solo en unos diez minutos. Para quedarte en una versión, usa `apple-tools-mcp@1.4.0` en la configuración en lugar de `apple-tools-mcp`.

## Primer uso y permisos

macOS pide permiso la primera vez que una herramienta accede a una app, y solo tú puedes concederlo. El permiso para Mail, Notas y Mensajes pertenece a la app que ejecuta el servidor, así que, si usas otra app de IA, macOS volverá a pedirlo. En Calendario, Recordatorios y Contactos, la solicitud puede aparecer a nombre de un programa auxiliar, como Apple Calendar MCP Helper. El historial de mensajes necesita Acceso total al disco (Full Disk Access). macOS nunca lo solicita, y puedes omitirlo si no necesitas el historial. Ejecuta `uvx apple-tools-mcp doctor` cuando quieras para revisar tu Mac y la configuración sin cambiar nada.

## Qué puede hacer sin preguntarte

Si conectas a mano y no tocas los valores predeterminados, Mensajes puede enviar mensajes, Notas puede eliminar notas y Atajos puede ejecutar cualquier atajo. Calendario, Mail, Recordatorios, Contactos, Archivos y Sistema también pueden hacer cambios. De forma predeterminada, Mail guarda borradores y no puede enviar correos, aunque sí puede eliminarlos. Con los paquetes `.mcpb` de Claude Desktop, Mail también puede enviar correos de forma predeterminada.

Puedes activar solicitudes de confirmación para Mail y Mensajes, aunque están desactivadas de forma predeterminada y necesitan una app de IA que pueda mostrar formularios MCP. Los modos de seguridad limitan los cambios, pero nunca la lectura. Todo lo que lee el servidor llega a tu app de IA, que puede enviarlo a su proveedor de modelos. La tabla completa está en [SECURITY.md](../../SECURITY.md).

## Apps

| App | Qué hace | Acceso en macOS |
| --- | --- | --- |
| [Mail](../../AppleMail-MCP/README.md) | Buscar, leer, preparar borradores, enviar, mover, eliminar, guardar archivos adjuntos | Automatización |
| [Calendario](../../Apple-Calendar-MCP/README.md) | Leer, crear, actualizar y eliminar eventos, encontrar horas libres | Calendarios |
| [Recordatorios](../../AppleReminders-MCP/README.md) | Leer, crear, actualizar, completar y eliminar recordatorios y listas | Recordatorios |
| [Mensajes](../../AppleMessages-MCP/README.md) | Leer el historial, enviar mensajes y archivos, marcar como leído | Automatización, y Acceso total al disco para el historial y el envío de archivos |
| [Contactos](../../AppleContacts-MCP/README.md) | Buscar, encontrar duplicados, crear, actualizar y eliminar contactos | Contactos |
| [Notas](../../AppleNotes-MCP/README.md) | Buscar, leer, crear, actualizar, mover y eliminar notas y carpetas | Automatización |
| [Atajos](../../AppleShortcuts-MCP/README.md) | Listar, ver y ejecutar atajos | Normalmente ninguno |
| [Archivos](../../AppleFiles-MCP/README.md) | Listar, buscar, leer, mover, etiquetar, editar y abrir archivos | Escritorio, Documentos, Descargas y iCloud Drive de forma predeterminada |
| [Sistema](../../AppleSystem-MCP/README.md) | Información de tu Mac, portapapeles, ajustes, notificaciones, interfaz de las apps permitidas | Accesibilidad o Automatización para algunas acciones |
| [Mapas](../../AppleMaps-MCP/README.md) | Buscar lugares, obtener indicaciones, abrir Mapas de Apple | Ninguno |

Cinco servidores compilan pequeños programas auxiliares en Swift la primera vez que se usan (Calendario, Recordatorios, Contactos, Mapas y Sistema). Las herramientas opcionales siguen desactivadas hasta que las configures: [Fotos, Música e instantáneas de Casa](../../Apple-Tools-MCP/README.md#photos-music-and-home) y [datos exportados de Salud](../../Apple-Tools-MCP/README.md#apple-health-and-fitness).

## Una sola app, o una lista de herramientas más corta

Cada app también se publica como paquete propio, por ejemplo `uvx apple-mcp-mail`. El nombre exacto está en el README de cada una. Si tu app de IA carga todas las herramientas en el contexto, define `APPLE_AGENT_MCP_TOOL_LIST=search` o usa como valor nombres de apps, por ejemplo `calendar,mail`. Las herramientas que no aparecen en la lista se pueden seguir llamando por su nombre, así que esto acorta la lista y nunca es un ajuste de seguridad.

## Exigir un token por HTTP

`stdio` es el transporte predeterminado y no necesita token. Streamable HTTP escucha solo en la interfaz de loopback de tu Mac y siempre exige un token bearer. Los detalles de configuración, incluida la de Codex, están en [Streamable HTTP authentication](../../SECURITY.md#streamable-http-authentication).

## Enlaces

Mantenido por [Jonathan R. Reed](../../AUTHORS.md). El [caso de estudio](https://jonathanrreed.com/projects/apple-mcps/) explica cómo funcionan los permisos y las pruebas.

En inglés: [Seguridad](../../SECURITY.md) | [Solución de problemas](../troubleshooting.md) | [Contribuir](../../CONTRIBUTING.md) | [Registro de cambios](../../CHANGELOG.md) | [Compatibilidad con MCP](../mcp-compatibility.md) | [Publicación](../publishing.md) | [Para agentes de IA](../../llms-install.md) | [Aviso de marcas](../../NOTICE.md)
