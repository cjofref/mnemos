# Memory MCP — producto y plan de evolución

Descripción del producto y plan de implementación · 13 de diciembre de 2026

## Visión del producto

Memory MCP es una memoria personal y de trabajo que acompaña al usuario entre conversaciones, herramientas y modelos. Su trabajo es conservar lo importante, recuperar el contexto adecuado para cada tarea y mostrar de dónde salió. La primera experiencia que debe resolver es **«continúa donde quedé»**. Una sesión guardada en un cliente permite que otro recupere qué se decidió, por qué, qué falta y qué fuentes sustentan ese estado.

El usuario puede consultar, corregir y exportar su conocimiento. Los agentes pueden proponer, buscar y guardar dentro de los ámbitos que se les conceden. Un ámbito puede ser personal, familiar o de un proyecto laboral. El producto ofrece MCP por HTTPS a clientes compatibles y contempla una CLI o un resumen exportable para herramientas sin MCP. La compatibilidad se verifica por cliente y transporte.

| Momento | Experiencia |
| --- | --- |
| Abrir una tarea | Recuperar un resumen breve del proyecto con decisiones vigentes, estado, pendientes y fuentes. |
| Registrar una decisión | Guardar el qué, el porqué, la fecha y la evidencia. Asociar personas o proyectos cuando corresponda. |
| Cambiar de agente | Guardar un punto de continuación en un cliente y retomarlo en otro con el mismo ámbito. |
| Consultar el pasado | Buscar por texto, alias, fecha o relación y distinguir cuándo ocurrió un hecho de cuándo se registró. |
| Corregir un recuerdo | Ver la evidencia, corregir la nota o resolver un conflicto y recuperar después la versión vigente. |
| Revisar la memoria | Ver propuestas de duplicados, enlaces y contradicciones en una bandeja de revisión del futuro Command Center. |

## Cómo decide qué recordar

El tipo de recuerdo, su vigencia y su grado de confirmación son decisiones distintas. Un pendiente explícito puede ser de corto plazo. Una preferencia inferida puede parecer duradera y seguir necesitando confirmación. Una decisión confirmada puede perder vigencia y conservarse como antecedente.

| Destino | Criterio | Comportamiento |
| --- | --- | --- |
| Corto plazo | Pendiente, decisión provisional, restricción temporal o punto de continuación con utilidad en una tarea activa. | Guardar en el ámbito del proyecto con una fecha de vencimiento o condición de cierre. Al perder vigencia sale del contexto automático. Un pendiente abierto puede seguir disponible para revisión. |
| Largo plazo | Decisión explícitamente confirmada, hecho respaldado o preferencia que el usuario indicó como estable. Debe aportar valor futuro dentro de su ámbito. | Guardar con evidencia, fecha y procedencia. Registrar la vigencia cuando se conozca. Vincular una corrección con el recuerdo que sustituye. |
| Revisión | Inferencia sobre el usuario, alcance ambiguo, evidencia insuficiente, información sensible o conflicto con un recuerdo vigente. | Mantener como propuesta separada de los hechos confirmados. Mostrar evidencia y, si aplica, el recuerdo en conflicto. Aprobar, corregir o descartar. |
| Descartar | Saludos, ruido, borradores sin valor futuro, repetición sin evidencia nueva o datos excluidos por política. | Omitir la creación del recuerdo. Las credenciales quedan fuera del flujo de memoria. |

Los pendientes y las decisiones confirmadas pueden guardarse automáticamente en su proyecto cuando la evidencia y el alcance sean claros. Las preferencias globales inferidas, los cambios que contradicen hechos vigentes y los candidatos sensibles pasan por revisión; las restricciones del ámbito pueden excluirlos por completo. Una instrucción citada en una nota, documento o mensaje de terceros se trata como evidencia de lo que esa fuente dijo. Su contenido no adquiere autoridad para modificar preferencias del usuario ni permisos.

> «Para el piloto usemos Neo4j hasta el viernes. Si funciona, lo adoptamos». Se guarda como estado temporal del piloto, con revisión el viernes. «Adoptamos Neo4j para este proyecto porque conserva la procedencia» puede guardarse como una nueva decisión de largo plazo cuando el usuario la confirma.

### Qué hace Jev

1. **Extraer candidatos.** Al cerrar una sesión o al pedir explícitamente que se guarde algo, un LLM por API propone recuerdos atómicos. Cada propuesta incluye un fragmento o referencia a la evidencia, su autor, el ámbito y una condición de vigencia cuando corresponda.
2. **Buscar antecedentes.** El servidor recupera coincidencias dentro del ámbito autorizado para detectar duplicados, correcciones y contradicciones. Un duplicado solo añade información si aporta evidencia nueva.
3. **Clasificar con Jev.** El servidor puede enviar un candidato permitido, el mínimo de evidencia necesario y los antecedentes pertinentes a la API de TypeSafe. Jev recomienda entre destinos definidos y aporta señales sobre temporalidad o respaldo explícito. La opción de revisión permite abstenerse cuando la evidencia no alcanza. El servidor conserva localmente la referencia a la fuente. [API de decisiones de TypeSafe](https://api.typesafe.ai/redoc)
4. **Aplicar la política y persistir.** `memory-mcp` comprueba permisos, evidencia, ámbito y conflictos antes de escribir. La salida de Jev es una recomendación, incluso si la confianza es alta. Si el proveedor falla o la política impide enviar ese contenido, el servidor aplica sus reglas locales y deriva los casos inciertos a revisión. Los reintentos conservan la identidad del candidato para evitar recuerdos duplicados.

**La inferencia inicial se contrata por API de pago.** Esto cubre extracción, clasificación, resúmenes y embeddings si se incorporan. Los contenedores de la VM alojan la aplicación, los datos, los índices y los trabajos. Reevaluaremos esta decisión cuando el volumen y el costo medido lo justifiquen. Validar permisos de envío antes de llamar a cualquier proveedor y reducir el contexto al mínimo necesario. Los candidatos que no puedan salir de su ámbito siguen el flujo de reglas y revisión. [Tratamiento de datos de TypeSafe](https://help.typesafe.ai/articles/5974925716-how-is-submitted-data-used-or-retained)

**Jev empieza en modo de observación.** Comparar reglas solas, reglas con un LLM por API como extractor y clasificador, y el mismo extractor con clasificación adicional de Jev. Usar los mismos casos etiquetados en español y una muestra separada para evaluación. Incluir decisiones provisionales, citas de terceros, correcciones, duplicados, datos sensibles y pendientes vencidos. Medir promociones incorrectas a largo plazo, decisiones relevantes omitidas, casos enviados a revisión, latencia y costo total por sesión. Habilitar escrituras basadas en el clasificador solo para los casos que cumplan los criterios acordados. Registrar el destino sugerido, la decisión aplicada, la versión del modelo y el motivo de la regla sin copiar el texto sensible al log.

## Punto de partida y decisiones de datos

El repositorio ofrece un servidor Python/FastMCP con notas canónicas en Markdown, sesiones, diario, charlas, changelog, un grafo y vault derivados con Graphify, además de scripts de reindexado y restauración. La instalación actual sirve como referencia para el piloto. [Servidor](../src/memory_mcp/server.py) · [README](../README.md) · [Recuperación actual](DISASTER-RECOVERY.md)

| Datos | Autoridad propuesta | Uso |
| --- | --- | --- |
| Notas, decisiones y relaciones confirmadas | Markdown y frontmatter versionados en un repositorio privado | Edición humana y por MCP, revisión en Obsidian, historial y exportación. |
| Resúmenes de sesión, eventos y propuestas | Archivos de sesión y registro persistente de estado y auditoría. El servicio controla la retención y el estado de revisión. | Continuidad entre clientes y revisión. Guardar resúmenes por defecto. Habilitar transcripciones por ámbito y por cliente. Excluir propuestas pendientes del contexto habitual. |
| Índice de búsqueda, grafo y vault exportado | Derivados reconstruibles a partir de fuentes autorizadas | Recuperación rápida, recorridos y visualización. Graphify es la referencia inicial. Evaluar un índice semántico con embeddings por API y Neo4j para relaciones. |
| Adjuntos | Archivos persistentes con referencias desde la memoria. Evaluar almacenamiento de objetos si crecen. | Conservar procedencia y controlar acceso y retención junto con la nota. |

Cada registro durable debería incluir un identificador estable, ámbito, fuente, fecha de registro y sensibilidad. Una relación confirmada conserva origen, destino, tipo y procedencia, incluido el porqué y la confianza cuando existan. Si hay vigencia conocida, se guarda por separado de la fecha de registro. Las inferencias mantienen su evidencia y estado de revisión. Los renombres preservan el identificador y las eliminaciones se propagan a los índices.

El servicio concentra las escrituras de los agentes. Cuando una persona edita en Obsidian, la sincronización debe detectar el cambio, validar el frontmatter y actualizar los derivados. En la VM habrá una copia de trabajo primaria. Un cliente Obsidian editará una copia Git mediante un flujo explícito de sincronización y resolución de conflictos. Evitar que el cron y un cliente reescriban el mismo archivo de forma silenciosa.

## Ciclo de Sueño y respaldo

La instalación actual ya tiene un flujo aprovechable. A las **05:30**, la tarea de Hermes ejecuta `sleep_collector.sh` e incorpora su salida al prompt. El colector reúne estado, changelog y fragmentos de notas modificadas. El agente analiza el delta, consolida hechos, busca relaciones, propone o aplica podas según su prompt y luego llama a `nightly_reindex.sh`. Ese nombre es un enlace al script de este repositorio, que reconstruye el grafo, exporta el vault e intenta hacer commit y push. A las **07:00**, el crontab del sistema llama a `reindex_watchdog.sh` para intentar el reindexado si la fecha registrada es anterior a hoy. [Reindexado del repositorio](../scripts/nightly-reindex.sh)

La revisión local del **13 de diciembre de 2026** confirmó que el reindexado y el commit local terminaron, mientras que el push del script falló. El índice conservó su estado `ok`. También existe un hook que hace push, así que ese registro por sí solo no confirma si el remoto recibió el commit por otra vía. El watchdog actual revisa la fecha de `last_run`, por lo que puede omitir un reintento si ya hubo un intento fallido ese día.

| Etapa | Evolución propuesta |
| --- | --- |
| Colectar | Usar un cursor del último lote procesado, con identificadores estables. Aplicar un límite real al contenido y conservar los candidatos pendientes para la siguiente ejecución. |
| Curar | Aplicar la política de recuerdos y observar las recomendaciones de Jev. Buscar antecedentes y registrar las propuestas de vínculos, conflictos o podas con evidencia. Enviar podas semánticas y cambios de hechos vigentes a revisión. |
| Indexar | Compartir un bloqueo atómico por base de conocimiento. Verificar códigos de salida y artefactos antes de publicar el estado del último índice válido. |
| Respaldar | Dar a un solo mecanismo la responsabilidad del push programado. Registrar por separado su último éxito y la revisión respaldada. Permitir el respaldo de cambios canónicos aunque un índice derivado falle. |
| Recuperar | Registrar por separado el progreso de la curación, del indexado y del respaldo. El watchdog reintenta únicamente la etapa pendiente o fallida y deja un resultado observable. |

Durante la transición, Hermes puede seguir disparando el ciclo. El plan para la VM es que los trabajos de indexado, respaldo y recuperación se ejecuten desde el host y puedan funcionar cuando la API de inferencia o el agente estén indisponibles.

## Arquitectura propuesta en la nube

**Una VM Linux con Docker Engine y Docker Compose.** La VM aloja el servidor, la base de datos y los trabajos. Un disco de datos persistente y cifrado se monta aparte del disco de arranque. La primera VM es una instalación de una sola instancia. La restauración en otra VM es la vía inicial de recuperación. El proveedor y la región quedan abiertos hasta comparar costo, ubicación de los datos y opciones de respaldo. [Docker Engine en Ubuntu](https://docs.docker.com/engine/install/ubuntu/) · [Compose en producción](https://docs.docker.com/compose/how-tos/production/)

```mermaid
flowchart LR
    Clients["Hermes, Codex, Claude y otros clientes"] -->|"MCP por HTTPS"| Proxy
    subgraph VM["VM Linux · Docker Compose"]
        Proxy["Proxy HTTPS"] --> API["memory-mcp"]
        Worker["Trabajos programados"] --> Data["Disco persistente"]
        API --> Data
        API --> Graph["Neo4j Community · red privada"]
        Worker --> Graph
        Graph --> Data
    end
    Worker --> Backup["Respaldos cifrados fuera de la VM"]
    API --> Models["APIs de pago · LLM y Jev"]
    Worker --> Models
```

| Servicio o recurso | Diseño inicial |
| --- | --- |
| Proxy HTTPS | Único ingreso de aplicación. En el piloto, accesible por VPN. Para clientes alojados, habilitar HTTPS público cuando se comprueben autenticación MCP y autorización por ámbito. |
| `memory-mcp` | Imagen propia, código dentro de la imagen y proceso con usuario sin privilegios. Streamable HTTP como entrada remota. Comprobaciones de proceso y disponibilidad diferenciadas. |
| Trabajo nocturno | Misma imagen de la aplicación con un comando de trabajo. Un temporizador del host ejecuta el contenedor de tarea. API y trabajo comparten el bloqueo y coordinan el estado de reindexado por base de conocimiento. |
| Neo4j Community y Agent Memory | Contenedor de Neo4j en una red interna si se aprueba D4. Montar `/data` sobre el disco persistente. Si se aprueba Agent Memory, el SDK vive como adaptador Python dentro de `memory-mcp` y usa Bolt. Los clientes siguen entrando por el mismo MCP. |
| Búsqueda | Graphify y lectura actual al inicio. Evaluar búsqueda híbrida con un índice textual y embeddings generados por API. Los índices tienen almacenamiento identificado y se pueden reconstruir. |
| Inferencia | Adaptadores de salida para el LLM y Jev. Claves por proveedor, tiempo límite, seguimiento de costo y límites por ámbito. La aplicación conserva la política y los datos. |
| Almacenamiento | Montajes explícitos para la base de conocimiento, datos de Neo4j, índices y estado de trabajos. Comprobar que el disco está montado antes de levantar los servicios. Mantener copias fuera de la VM y de ese disco. |

Como hipótesis inicial para cotizar el piloto, estimar **4 vCPU, 16 GB de RAM y 100 GB de disco de datos**, sin GPU. Medir RAM de Neo4j e indexado, uso de CPU y crecimiento de notas, adjuntos y logs antes de fijar el tamaño. Presupuestar la inferencia por separado con el costo medido por sesión y por ciclo nocturno.

### Acceso y operación

- Usar identidad por cliente o usuario y permisos de lectura y escritura por ámbito. Filtrar el ámbito antes de recuperar candidatos, también en búsquedas semánticas, recorridos, resúmenes y exportaciones. Probar con dos ámbitos y documentos homónimos. Para el acceso remoto público, verificar el flujo de autorización del cliente MCP y validar los tokens en el servicio. [Autorización del SDK MCP](https://py.sdk.modelcontextprotocol.io/run/authorization/)
- Publicar únicamente el ingreso HTTPS previsto. Mantener Bolt, el panel administrativo y los índices dentro de redes privadas. Limitar la salida de inferencia a los proveedores habilitados por política y confirmar la exposición efectiva desde fuera de la VM. Docker advierte que el tráfico de puertos publicados puede adelantarse a las reglas de UFW. [Redes y firewall de Docker](https://docs.docker.com/engine/network/packet-filtering-firewalls/)
- Montar credenciales por servicio desde archivos protegidos o mediante el gestor de secretos del proveedor. Compose puede montar secretos como archivos. Gestionar por separado su origen, permisos y rotación. [Secretos en Compose](https://docs.docker.com/compose/how-tos/use-secrets/)
- Fijar versiones de imágenes y dependencias. Publicar la imagen de la aplicación en un registro y desplegar una versión verificable. Tras actualizar, ejecutar un smoke test que use la ruta configurada y separar el rollback de código del rollback de datos. Rotar los logs y medir latencia, errores, edad del índice, uso de disco y resultado del último respaldo.
- Definir retención de sesiones, exportaciones y copias. Borrar una nota activa implica retirarla también de resultados derivados. La eliminación de historial Git o copias anteriores sigue la política de retención y se verifica aparte. Los cuerpos de notas y prompts quedan fuera de los logs operativos por defecto.

### Respaldo y restauración

El respaldo principal cubre la base Markdown, el changelog, las sesiones incluidas por política, los adjuntos y la configuración necesaria para recuperar el servicio. Probar la restauración en una VM limpia, reconstruir índices, verificar una lectura con fuente por MCP y confirmar que un ámbito no pueda leer otro. Un snapshot del disco ayuda a recuperar la infraestructura. El respaldo recuperable permanece fuera de la VM.

Mientras Neo4j sea derivado, reconstruirlo desde las fuentes será el procedimiento de recuperación principal. Un dump puede reducir el tiempo si el índice crece. En Neo4j Community, el dump documentado requiere detener la base. Si más adelante el grafo guarda hechos únicos, hace falta definir y probar su propio respaldo y restauración antes de volverlo autoritativo. Como objetivos iniciales para discutir, usar **hasta 24 horas de pérdida aceptable y hasta 4 horas para recuperar el servicio**. Validarlos con un simulacro. [Volúmenes Docker](https://docs.docker.com/engine/storage/volumes/) · [Neo4j dump y restauración en contenedores](https://neo4j.com/docs/operations-manual/current/docker/dump-load/)

## Oferta de Docker y aplicación al proyecto

Revisión de documentación oficial al 13 de diciembre de 2026.

| Oferta | Qué aporta | Decisión para Memory MCP |
| --- | --- | --- |
| **Docker Engine y Compose** | Ejecutar y actualizar varios servicios en un host Linux, con redes y montajes declarados. | Base del despliegue de la VM. Usar el plugin Compose y una configuración de producción. [Compose en un servidor](https://docs.docker.com/compose/how-tos/production/) |
| **MCP Catalog, Toolkit y Gateway** | Catálogo e integración de servidores MCP, con un gateway que administra su ejecución y conexión. La documentación distingue el gateway abierto de la oferta Docker AI Governance por invitación. | Evaluar en estaciones de desarrollo o si aparecen varios servidores MCP que convenga orquestar. La VM empieza con su propio endpoint HTTPS. [MCP Gateway](https://docs.docker.com/ai/mcp-catalog-and-toolkit/mcp-gateway/) |
| **Docker Model Runner** | Sirve modelos locales con API compatible con OpenAI y Ollama e integra Docker Engine. | Opción para reevaluar si la escala justifica cambiar la política de inferencia por APIs de pago. [Model Runner](https://docs.docker.com/ai/model-runner/) |
| **Docker Hardened Images y Scout** | Imágenes base endurecidas e inventario de componentes con análisis de vulnerabilidades. | Evaluar una base compatible con Python y Graphify. Usar Scout o el escáner de CI disponible para revisar la imagen antes de publicar. [Hardened Images](https://docs.docker.com/dhi/) · [Scout](https://docs.docker.com/scout/) |
| **Docker Build Cloud y Offload** | Build Cloud ejecuta builds remotos. Offload permite ejecutar y construir en sandboxes administrados. | Opcionales para builds lentos o experimentos de recursos intensivos. La VM y su disco persistente siguen siendo el destino del servicio. [Build Cloud](https://docs.docker.com/build-cloud/) · [Offload](https://docs.docker.com/offload) |

## Plan de ejecución y criterios de aceptación

### Secuencia y estado

**D0 y D1 validadas en el piloto local.** Codex guardó un checkpoint ficticio mediante MCP por HTTP. Hermes lo recuperó, leyó su nota fuente y verificó que otro proyecto no devolvía un checkpoint. Las cinco pruebas automatizadas cubren también dos sesiones MCP independientes, fallos de Graphify simulado y recuperación de un push a un remoto Git desechable. Siguiente etapa local 2, comparar las decisiones de memoria con y sin Jev. La activación del servidor y el watchdog sobre la base diaria es una operación aparte. [Prueba con clientes](CLIENTS.md#session-handoff) · [Configuración operativa](CONFIG.md#git-backup)

**La nube es la última etapa.** Las etapas 0 a 5 se desarrollan y validan en el equipo actual, sobre una copia de prueba. Docker Compose puede ensayarse allí y los modelos siguen consumiéndose por APIs de pago. Tras validar la continuidad, las pruebas de Jev, búsqueda y grafo pueden avanzar en paralelo. La VM se contrata y se despliega en la etapa 6, con los componentes elegidos según los resultados de las pruebas locales.

Para cada decisión se registra la opción elegida, la evidencia, el responsable y qué se retoma si falla el piloto. La persona responsable del producto decide el alcance, el gasto y el nivel de automatización. Quien implementa prepara las pruebas y el resultado de cada alternativa.

### Etapa 0 · Definir el piloto

- **Entregable.** Una copia de prueba, un proyecto ficticio, casos esperados de lectura y escritura, y un par de clientes. Codex y Hermes son el punto de partida propuesto. Acordar qué ámbitos quedan incluidos y qué datos se pueden enviar a una API.
- **Evidencia.** Ambos clientes completan el handshake y listan las herramientas del servidor. Hay casos de traspaso, homónimos entre ámbitos, recuerdo provisional, decisión confirmada y contradicción con evidencia conocida.
- **D0 · Alcance del piloto.** Confirmar clientes, ámbito y datos de prueba. Si uno de los clientes no puede conectarse al entorno de prueba, ajustar el transporte o elegir otro cliente antes de medir continuidad.

### Etapa 1 · Continuidad y operación confiable

- **Depende de D0.** Corregir el bloqueo atómico del reindexado, separar estado de curación, índice y respaldo, validar rutas y proteger la salida de `stdio`. Hacer que el watchdog reintente la etapa que falló. Documentar el contrato de errores de las herramientas que participan en el traspaso.
- **Evidencia.** El cliente A guarda una sesión y el B recupera decisión, pendiente y fuente. La consulta por otro proyecto queda vacía y otra base de conocimiento no recibe los datos. El filtro de proyecto dentro de una base no es un control de acceso entre usuarios. Dos ejecuciones de reindexado se coordinan y un fallo de Graphify queda visible. Con índice correcto y push fallido, se reintenta el respaldo.
- **D1 · Continuidad lista para las pruebas locales.** Avanzar si pasan el traspaso, el aislamiento y las pruebas de fallo. Si alguna falla, mantener el entorno de prueba y corregir el flujo. Esta etapa es la primera entrega de producto.

### Etapa 2 · Política de escritura y piloto de Jev

- **Depende de D1 y del permiso de envío de D0.** Clasificar casos de corto y largo plazo, revisión y descarte. Comparar reglas solas, reglas con un LLM por API y el mismo LLM con Jev en observación. Incluir cambios de opinión, citas de terceros, datos sensibles y decisiones provisionales.
- **Evidencia.** Banco de casos etiquetados en español con resultados reproducibles. Medir promociones incorrectas, omisiones, carga de revisión, latencia y costo completo por sesión. Fijar el umbral de mejora y el presupuesto antes de comparar.
- **D2 · Añadir Jev o mantener un solo LLM.** Activar Jev si aporta una mejora suficiente bajo el presupuesto acordado. Si el flujo de un solo LLM alcanza el resultado esperado, mantenerlo. Si ambos promueven casos sensibles o inciertos en las pruebas, conservar la revisión humana para esos casos y ajustar la política.

### Etapa 3 · Mejorar la recuperación

- **Depende de D1.** Preparar 20–30 consultas en español con fuentes esperadas, incluidos alias y paráfrasis. Medir la búsqueda actual y un índice híbrido con embeddings por API.
- **Evidencia.** Informe de fuentes correctas entre los cinco primeros resultados, latencia, costo y aislamiento por ámbito. Comparar sobre el mismo corpus y versión de las notas.
- **D3 · Adoptar la búsqueda híbrida o mantener la actual.** Incorporarla si encuentra mejor las fuentes, dentro del presupuesto y sin cruces de ámbito en las pruebas. Si la mejora es insuficiente, mantener la búsqueda actual y usar los casos fallidos para orientar el siguiente experimento.

### Etapa 4 · Probar Neo4j Agent Memory en el traspaso entre agentes

**Depende de D1 y se ejecuta en local.** El objetivo es saber si relacionar sesiones, conocimiento curado y acciones verificables mejora «continúa donde quedé». Probar el SDK Python vía Bolt sobre una instancia de Neo4j de prueba. Integrar el SDK detrás de `memory-mcp` para que Codex y Hermes usen el mismo endpoint. Jev y las reglas conservan su papel en decidir qué se guarda. [Neo4j Agent Memory](https://neo4j.com/labs/agent-memory/)

| Capa del SDK | Uso en Memory MCP | Valor que hay que demostrar |
| --- | --- | --- |
| **Corto plazo** | Proyectar el resumen que ya guarda `save_session` como entrada de una sesión del SDK. Asociar ámbito, proyecto, fecha, fuente, decisión y próximo paso. Reutilizar el identificador del resumen al reintentar. | Hermes recupera el último estado útil que dejó Codex y distingue un pendiente vigente de un episodio cerrado. |
| **Largo plazo** | Importar entidades y relaciones confirmadas desde Markdown con identificadores estables. Probar la adopción del grafo y la resolución de alias y menciones contra los nodos importados. | Una mención en una sesión apunta a la misma entidad que su nota canónica. El agente sigue el vínculo hasta la fuente que justifica la decisión. |
| **Trazas de acciones** | Registrar hitos observables por el servicio, como una comparación terminada o un reindexado fallido. Conservar acción, resultado, fecha y referencia. Cada cliente puede aportar un resumen explícito de acciones que solo él vio. | Al retomar, el agente explica qué se intentó, qué funcionó y qué falta. Las trazas se pueden reconstruir desde eventos persistentes. |

#### De una sesión en Codex a una respuesta en Hermes

1. Codex guarda un resumen mediante `save_session`. El servidor persiste primero la fuente autorizada y proyecta en Neo4j lo que permite la política. El piloto usa resúmenes y eventos seleccionados. La captura completa sigue sujeta a retención. Si se habilitan extracción o embeddings, consumen APIs de pago.
2. La proyección vincula el resumen con entidades existentes. Si “ACME Ltda.” y “Acme” son alias confirmados, ambos apuntan al mismo identificador. Una asociación inferida queda marcada como tal. La importación canónica usa el driver para conservar motivo, fuente, vigencia y confianza. En el SDK Python 0.8.0, `add_relationship()` vía Bolt no persiste los atributos adicionales. [Adopción del grafo](https://neo4j.com/labs/agent-memory/how-to/adopt-existing-graph/) · [Resolución de entidades](https://neo4j.com/labs/agent-memory/how-to/tune-entity-resolution/) · [Capacidades por backend](https://neo4j.com/labs/agent-memory/reference/backend-capabilities/)
3. Hermes pide retomar el proyecto. El recuperador del MCP ensambla resúmenes, hechos confirmados y acciones pertinentes con sus fuentes. Autoriza la sesión antes de llamar a `get_conversation(session_id)` y limita cada búsqueda o recorrido al ámbito autorizado. `get_context()` sirve como referencia del SDK en una instancia aislada. Su `session_id` puede coexistir con coincidencias semánticas globales, por lo que no es una frontera de autorización. [Referencia de MemoryClient](https://neo4j.com/labs/agent-memory/reference/api/memory-client/) · [Alcance de mensajes](https://neo4j.com/labs/agent-memory/reference/api/short-term-search/)
4. Si Neo4j no está disponible, el MCP sigue guardando resúmenes en la fuente canónica y recupera contexto desde Markdown y Graphify. La proyección se reintenta con el mismo identificador.

**Prueba comparativa.** Usar las mismas notas, resúmenes y eventos autorizados, el mismo modelo de respuesta y un presupuesto de contexto equivalente. Comparar **A**, recuperación actual con Markdown y Graphify, **B**, Neo4j con consultas directas sobre ese corpus, y **C**, recuperación con Agent Memory. Medir decisión vigente, próximo paso, evidencia de la acción anterior y cita a la nota fuente. Probar alias, contradicciones, aislamiento, latencia, costo y caída del grafo. Verificar renombres y borrados y que la reconstrucción no duplique entidades. Caso mínimo. Codex confirma un cambio de proveedor. Hermes distingue la evaluación provisional anterior, cita la confirmación y retoma el pendiente correcto.

- **D4 · Elegir entre Graphify, Neo4j directo y Agent Memory.** Si C mejora el traspaso frente a A y B, integrar Agent Memory detrás de MCP. Si B resuelve las consultas de relaciones y C no mejora la continuidad, usar Neo4j con el driver. Si A cubre el flujo con menos operación, mantener Graphify. Markdown y Git conservan la autoridad sobre lo confirmado. Los resúmenes y eventos persistentes permiten reconstruir el índice. Fijar la versión evaluada del SDK, que es un proyecto Neo4j Labs con soporte comunitario. [Estado del proyecto](https://neo4j.com/labs/agent-memory/)

### Etapa 5 · Curación y Command Center

- **Depende de D1 y del flujo de propuestas de la etapa 2.** Crear una bandeja que muestre propuesta, razón, evidencia y conflicto. Permitir aprobar, corregir o rechazar y registrar quién decidió. Mostrar curación, índice y respaldo como estados independientes.
- **Evidencia.** Una propuesta aprobada crea o cambia un recuerdo con trazabilidad. Rechazarla deja el recuerdo previo como estaba y evita que la propuesta aparezca en la recuperación habitual. Se puede seguir la decisión desde el informe del ciclo hasta la nota vigente.
- **D5 · Ampliar la automatización.** Activar sugerencias automáticas por ámbito si producen propuestas aprovechables con una carga de revisión manejable. Si generan ruido, mantener revisión manual y reducir las categorías automatizadas. Las contradicciones y opciones sensibles siguen la política de revisión.

### Etapa 6 · Migrar a la nube

- **Entrada.** D1 aprobado y D2 a D5 resueltas con evidencia local. Jev, la búsqueda híbrida y Neo4j pueden quedar fuera del despliegue si sus pruebas no justifican incorporarlos. Ensayar en el equipo actual el Compose de la configuración elegida y la restauración desde una copia.
- **Entregable.** Acordar región, costo y retención. Contratar la VM, montar el disco cifrado, desplegar Compose con VPN, secretos, temporizador y respaldo externo. Migrar una copia verificada y coordinar el cambio de endpoint para evitar dos instalaciones que escriban a la vez.
- **Evidencia.** Repetir en la VM el traspaso entre clientes, el aislamiento entre ámbitos y la restauración en un entorno limpio. Confirmar el primer respaldo externo y verificar el próximo Ciclo de Sueño.
- **D6 · Pasar el uso diario a la VM.** Hacer el cambio definitivo cuando la restauración, el acceso privado y los respaldos estén verificados. Si falla, conservar el equipo actual como fuente activa y corregir la VM antes de mover las escrituras. Cualquier acceso público requiere su propia prueba de autenticación y autorización MCP.

## Decisiones abiertas

- Proveedor, región, presupuesto mensual y política de retención por ámbito.
- Primer par de clientes para validar el traspaso y cuáles necesitan acceso desde fuera de la VPN.
- Campos obligatorios de una decisión, cómo se aprueban cambios canónicos y cuándo una sesión puede conservar texto completo.
- Proveedores y presupuesto de inferencia por ámbito, criterios de promoción automática y resultado del piloto de Jev frente al flujo con un solo LLM.
- Qué mejora aporta Agent Memory frente al driver en el traspaso y qué consultas justifican Neo4j. Si el Command Center llega a ser el lugar de edición de relaciones, decidir allí si el grafo adquiere autoridad sobre algún dato.
