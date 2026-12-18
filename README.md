# Agentic SDLC · Cliente de memoria

Cliente JSON de consulta y propuesta para personas y agentes con acceso al terminal. Un proceso independiente por operación, sin SDK de proveedor. El directorio skills incluye una guía opcional y portable. No instala extensiones ni observa la terminal.

Usa --kind ADR, PDR o MD (valor inicial). La búsqueda exige todas las palabras como fragmentos literales, sin distinguir acentos ni mayúsculas. Se busca en título, cuerpo, fuente, tipo e ID. Un error del servicio produce un código de salida distinto de cero. Las fuentes declaradas requieren comprobación independiente.

Ejecuta `python3 agentic-sdlc/test_flow.py` desde el directorio padre para probar el recorrido entre procesos.

## Capturar durante el desarrollo

El [adaptador de Git](CAPTURE.md) prepara una vista previa de la microdecisión y de los archivos de un cambio antes de proponerlos. No instala hooks ni requiere un proveedor de agentes concreto.

Para enviar una propuesta desde un programa usa `python3 recall.py --data RUTA --project NOMBRE propose --stdin --request-id CLAVE`. La entrada admite un objeto JSON UTF-8 de hasta 64 KiB con cuatro campos de texto exactos, kind, title, body y source. La clave viaja fuera del documento. Los campos en argumentos y la entrada estándar son mutuamente excluyentes. Evita pasar el contenido a través de argumentos del proceso productor o dejarlo en trazas. Comprueba los permisos del directorio y de cualquier archivo de origen. El almacenamiento local conserva el texto.

## Empezar por la tarea

Consulta `catalog` y toma datos verificables de lo que vas a modificar. Por ejemplo, si existe el tipo window del contrato del servicio, una persona que planifica mantenimiento en UTC puede consultar sin conocer el texto o la identidad de la decisión.

```sh
printf '%s\n' '{"subjects":[{"type":"window","values":{"zone":"UTC"}}]}' | python3 recall.py --data RUTA context
```

La [skill recordar](skills/recordar/SKILL.md) explica cómo seleccionar, aclarar y citar. El cliente solicita primero una huella y vuelve a resolver antes de mostrar resultados. Requiere el servicio actualizado. Un error descarta el paquete. Conserva `find` para candidatos literales y distingue cobertura de certeza.

Al proponer se escribe la clave en stderr antes de enviar. Para una respuesta perdida, comprueba el proyecto y usa `--request-id CLAVE` con el mismo contenido y canal en el servidor actualizado. Si falta la clave, el servidor es anterior o el recibo es histórico, pide a revisión que compruebe el estado. Evita repetir sin clave. La implementación anterior de v1 rechaza el campo adicional.

## Vocabulario dinámico

El cliente descubre los tipos del proyecto en cada invocación. Desde la raíz de este repositorio reemplaza RUTA por el directorio privado del servicio. Usa `catalog --version N` para consultar una definición anterior. En las consultas de vínculos comprueba `direction` y la procedencia de ambos extremos.

```sh
python3 recall.py --data RUTA catalog
python3 recall.py --data RUTA items
python3 recall.py --data RUTA items --id UUID
python3 recall.py --data RUTA item < propuesta.json
python3 recall.py --data RUTA link < vinculo.json
```

Ejemplos de entrada si se han publicado el concepto window y la relación limits. Sustituye la versión del catálogo, los identificadores y las revisiones por los obtenidos del servicio. El segundo ejemplo requiere que ambos extremos estén confirmados.

```json
{"version":3,"request_id":"ejemplo-1","type":"window","title":"Viernes","values":{"zone":"UTC"},"source":"Agenda v1"}
```

```json
{"version":3,"request_id":"ejemplo-2","type":"limits","origin":{"id":"UUID_DECISION","revision":2},"target":{"id":"UUID_FICHA","revision":2},"source":"Acta v1"}
```

Ante una respuesta perdida, repetir la misma petición con la misma clave permite recuperar el recibo. Para una propuesta distinta usa otra clave. Si hay un conflicto, vuelve a leer antes de decidir. La revisión de propuestas y la publicación de tipos se hacen en el portal. El cliente de terminal carece de esas facultades. Ejecuta `python3 -B -m unittest -v` con los repositorios hermanos para probar el recorrido.

## Probar el recorrido completo

Prototipo para un único usuario local de confianza. Usa Python 3.11 o posterior en Linux o macOS. La terminal usa la biblioteca estándar. El servicio utiliza jsonschema en un entorno virtual. Desde un directorio de trabajo nuevo, deja estos tres repositorios como hermanos. Los comandos usan las ramas de prueba. Tras su integración se puede omitir la opción de rama en los tres repositorios.

```sh
git clone --branch codex/catalogo-v2 https://github.com/ivan-llorente/agentic-sdlc.git
git clone --branch codex/catalogo-v2 https://github.com/ivan-llorente/agentic-sdlc-brain.git
git clone --branch codex/catalogo-v2 https://github.com/ivan-llorente/agentic-sdlc-ui.git
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r agentic-sdlc-brain/requirements.txt
python3 agentic-sdlc-brain/server.py --project laboratorio --data ./datos-lab
```

Abre en tu navegador local la URL privada impresa por el servicio. Solo se escucha en 127.0.0.1. Usa «Nueva propuesta» en la web o ejecuta este ejemplo ficticio en otra terminal desde el mismo directorio padre.

```sh
python3 agentic-sdlc/recall.py --data ./datos-lab propose --title 'Conservar referencia' --body 'El importador Norte la usa hasta migrar a v2.' --source 'Contrato CSV v1 §3'
python3 agentic-sdlc/recall.py --data ./datos-lab find referencia
```

La primera consulta devuelve una lista vacía. En «Por revisar», actualiza, lee la propuesta y confirma. Repite la consulta desde otra terminal. Reinicia el servidor con el mismo directorio y repite. Para retirar el registro usa «Confirmadas» y «Retirar». La consulta siguiente debe quedar vacía. Al reiniciar cambia la URL de revisión.

Usa un directorio privado nuevo por proyecto fuera de los repositorios. No compartas la URL, el historial de consola, la base ni client.json. Las credenciales de sesión son locales. No hay aislamiento frente a otros procesos con tu cuenta, acreditación individual, cifrado en disco ni autorización empresarial. No expongas el puerto ni uses datos sensibles. Retirar excluye de consultas futuras y conserva el historial local. No borra copias ya leídas. Confirmar una decisión no crea una norma.

## Una ficha conocida

Usa el mismo lector para cualquier tipo con clave declarada. Estos ejemplos suponen tipos publicados en el catálogo local.

```sh
python3 recall.py --data lab catalog --keys
python3 recall.py --data lab get term --key code=borrador --text
python3 recall.py --data lab get route --repo acme/web --key method=GET --key pattern=/drafts
printf '%s\n' '{"number":17,"flag":false}' | python3 recall.py --data lab get sample --stdin
```

`--key` acepta texto exacto. Los componentes se nombran, incluso para una clave simple. Para claves tipadas o sensibles, elige `--stdin` y una fuente protegida sin historial. El límite es 64 KiB, incluido el cuerpo enviado. Solo se pide `--repo` para un tipo de repositorio. Usa su identificador autorizado. La lectura funciona sin Git. Puedes exigir el proyecto con `--project lab` antes de la operación.

En `get`, la salida normal es JSON con `status` igual a `found` o `not_found` y salida 0. La segunda significa que no hay ficha visible para esa clave. Un fallo de transporte o del servicio devuelve 1. Un problema de uso, autorización, configuración o contrato devuelve 2. Consulta stderr para el diagnóstico. `--text` presenta un resumen para personas. Usa JSON para conservar identificadores y revisiones al automatizar.

Si el catálogo muestra `cardinality: one`, el tipo identifica una sola ficha en cada ámbito. Se consulta con `--single` sin componentes de clave. En un tipo de repositorio el identificador de repositorio sigue siendo obligatorio. Los nombres de estos ejemplos dependen del catálogo publicado.

```sh
python3 recall.py --data lab catalog --keys
python3 recall.py --data lab get inventory --repo acme/web --single --text
python3 recall.py --data lab get overview --single
```

Para `many`, conservar las claves de texto o tipadas. No se puede omitir el selector ni introducir un objeto de clave vacío. Si aparece `origin`, indica el origen declarado del tipo. Consultar la fuente y el estado de la ficha antes de usarla. La etiqueta de origen no representa una autorización. El servidor debe anunciar `type_profiles` para las declaraciones ampliadas.

## Enviar un lote para revisión

Consulta `catalog` y comprueba la capacidad `batches`. Usa un fichero privado con la intención completa y conserva su `request_id`. Ejemplo para un catálogo v2 con inventario único por repositorio y rutas por método y patrón.

```json
{
  "version":2, "request_id":"scan-18", "repository":"acme/web",
  "producer":"api-indexer", "source_revision":"a81c92",
  "observed_at":"2026-03-08T10:15:00Z", "work":{"system":"board","id":"T17"},
  "items":[
    {"type":"inventory","title":"Inventario de arquitectura","source":"Manifiesto","values":{"repo":"acme/web"}},
    {"type":"route","title":"Borradores","source":"API","values":{"repo":"acme/web","method":"GET","pattern":"/drafts"}}
  ]
}
```

```sh
python3 recall.py --data lab --project Laboratorio batch < lote.json
```

Un lote admite propuestas sobre tipos con identidad declarada en un único ámbito, hasta 64 KiB. Incluye cada clave una sola vez. Un elemento inválido rechaza el lote completo. Omitir repositorio en organización. Trabajo y fecha de observación son opcionales. Evita secretos y datos personales. El actor lo determina el servicio. Cada propuesta se revisa individualmente. No se realizan sustituciones.

Salida 0 devuelve JSON con `receipt` e indicador `replayed`. Guarda el recibo para conciliar, sin atribuirle vigencia. Salida 1 indica resultado desconocido. Repite el mismo envío con idéntico contenido y clave en el mismo proyecto y canal. Salida 2 indica rechazo, configuración incorrecta o conflicto. Revisa stderr, el catálogo y el recibo anterior antes de corregir. El índice del elemento empieza por 1.

### Cambiar una ficha con la misma clave

Con la capacidad `content_review`, lee la ficha vigente mediante `get`. En el lote añade a cada elemento que quieras revisar `"base":{"id":"UUID de la ficha","revision":2}` con los datos leídos. Conserva tipo, ámbito y clave. Incluye todos los valores que deban quedar, pues omitir uno opcional propone eliminarlo. Envía con `batch` y una nueva intención. El recibo devuelve el identificador de propuesta. Hasta la confirmación humana, `get` devuelve el contenido anterior. Si la base ha cambiado, concilia con la versión vigente antes de formular otra propuesta. Ante un resultado desconocido repite el envío original sin modificarlo.

### Proponer la retirada de una ficha

Comprueba en `catalog` la capacidad `withdrawal_review`. Lee la ficha con `get` en su ámbito exacto. Contrasta la evidencia de retirada con su fuente. Una lectura incompleta o una ruta ausente en un escaneo no demuestran que la ruta haya desaparecido.

Ejemplo ficticio de lote para `batch`. Sustituye la versión del catálogo, el UUID y la revisión por los que hayas comprobado. Usa una nueva intención y conserva el envío original.

```json
{
  "version":2, "request_id":"retire-21", "repository":"acme/web",
  "producer":"api-indexer", "source_revision":"b4d7c3",
  "items":[{
    "operation":"withdraw", "type":"route",
    "key":{"method":"GET","pattern":"/drafts"},
    "base":{"id":"a4ff19ac-383d-47ea-bea0-81dff9864004","revision":2},
    "reason":"Se eliminó la ruta al consolidar el listado.",
    "source":"Contrato de API, cambio 21"
  }]
}
```

Para una ficha única sustituye `key` por `"single":true`. Conserva el ámbito en el lote. Omite `repository` para tipos de organización. La propuesta requiere un motivo y una fuente, sin título ni valores nuevos.

El recibo identifica la propuesta. La ficha sigue disponible hasta que una persona confirme la retirada en el portal. Descartar la propuesta conserva la ficha. Confirmarla excluye la ficha y sus citas incluso de las consultas históricas. Para volver a ocupar la clave hace falta otra alta. Repetir el envío original recupera el recibo sin reactivar la ficha. Si cambia la revisión o la clave adquiere otro titular, vuelve a comprobar la evidencia antes de proponer nada.

## Lecturas técnicas

`python3 recall.py --data lab --project Laboratorio readings` devuelve con la credencial local las últimas lecturas completas visibles por repositorio, productor y tipo. `source_revision` identifica el código leído. `integrated` es la revisión integrada conocida para el repositorio o `null` si falta esa información. Una diferencia entre ambas exige comprobar qué cambió. No ordenes los identificadores como texto. Una lectura de un tipo no acredita la cobertura de otros conjuntos.

En una ficha gestionada por lectura, `get --text` identifica su lectura técnica. Contrasta el identificador con `readings`. Si cambió entre ambas consultas, vuelve a leer antes de citar la ficha. Para corregirla, revisar la fuente con el productor responsable. Se necesita otra lectura completa autorizada.

### Enviar una lectura completa

Exclusivo del productor autorizado. `snapshot` sustituye todas las fichas del conjunto especificado por las que figuran en el envío. Las ausentes dejan de estar visibles. Incluso un conjunto de cero elementos tiene este efecto. Un fallo de acceso, una interrupción o una lectura parcial no justifican enviar un vacío.

Ejemplo ficticio de primera lectura para un tipo `inventory` de origen `derived` con una ficha por repositorio. Usa las definiciones y la versión de tu catálogo. La generación de partida corresponde al último conjunto leído, inicialmente 0.

```json
{
  "request_id": "read-01", "version": 2, "repository": "acme/web",
  "producer": "indexer", "source_revision": "c1",
  "snapshot": {"type": "inventory", "generation": 0, "count": 1, "complete": true},
  "items": [
    {"type": "inventory", "title": "Inventario", "source": "Informe de lectura",
     "values": {"repo": "acme/web"}}
  ]
}
```

Antes de enviar, el operador verifica el informe de cobertura e instala en el servicio un permiso para la huella exacta del envío, el productor, el repositorio y el tipo. El operador inyecta la credencial dedicada en `SDLC_PRODUCER_TOKEN` solo en el proceso productor. Nunca ponerla en argumentos, JSON, historial de comandos ni código del proyecto. Usar únicamente el directorio de datos privado del servicio local de confianza. No utilizar el token de lectura o de revisión para esta operación.

```sh
python3 recall.py --data lab --project Laboratorio snapshot < lectura.json
```

Entrada JSON UTF-8 de hasta 64 KiB. No fragmentar el conjunto. Una ejecución realiza un solo intento.

- Salida 0 devuelve el recibo de lectura con la generación resultante y el indicador `replayed`. Guarda el envío y el recibo en almacenamiento protegido. Una repetición recupera el recibo original si el envío sigue autorizado.
- Salida 1 indica resultado desconocido. Repetir el envío íntegro con el mismo `request_id`. No avanzar la generación por suposición.
- Salida 2 indica entrada inválida, falta de permiso, rechazo o conflicto. Revisar la causa antes de actuar. Ante conflicto, comprobar el catálogo y la lectura vigente. No forzar el reemplazo incrementando la generación.

## Referencias de una lectura técnica

Si el catálogo anuncia `reading_references`, un elemento de `snapshot` puede incluir `references` según los campos declarados en su tipo. Por ejemplo, para un campo `routes` de cardinalidad `many` que apunta a `route` por nombre, incluir `"references":{"routes":[{"type":"route","name":"/drafts"}]}` al mismo nivel que `values`. Incluirlo al verificar la huella y la audiencia del envío completo. El canal `batch` de propuestas humanas rechaza este atributo.

Busca el UUID de una ficha con `reading` mediante `get` o `items`. Usa su identificador de ficha, no el de la lectura.

```sh
python3 recall.py --data lab --project Laboratorio references "$FICHA"
python3 recall.py --data lab --project Laboratorio references "$FICHA" --text
```

La primera variante imprime JSON. La segunda conserva orden, contexto, literales y fuentes en bloques. Inspecciona un destino resuelto con `items --id UUID`. Repite la consulta tras recibir otras fuentes. Pendiente significa que falta un destino visible. Evita elegir entre homónimos. Una cita histórica conserva su UUID y revisión aunque se reutilice la clave. Trabajo externo identifica un sistema y una unidad de trabajo dentro del ámbito del origen.

Una lectura correcta termina con código 0, incluso con referencias pendientes. El código 1 indica fallo de servicio o respuesta no verificable. El 2 pide comprobar la ficha, el acceso o la versión. Los fallos escriben en stderr.

### Impacto entre fichas

Si el catálogo incluye `capabilities.around`, parte de un UUID visible de ficha. La consulta de impacto es independiente de `context`. Por defecto entrega JSON, un salto, ambos sentidos y todos los campos.

```sh
python3 recall.py --data lab --project Laboratorio around "$FICHA"
python3 recall.py --data lab --project Laboratorio around "$FICHA" --depth 2 --direction in --field depends --text
```

Usa `--depth` de 1 a 3. Elige `in` para encontrar consumidores, `out` para seguir salidas y `both` para combinar los dos sentidos. Repite `--field` con los tipos de vínculo o campos de referencia declarados en tu catálogo. Se aplican en todo el recorrido. El ejemplo requiere que exista `depends`.

En texto, cada bloque indica cómo se llegó a la conexión y conserva la orientación original. Si A requiere B, una lectura entrante desde B muestra «A requiere B» y el UUID de A para continuar mediante `items --id`. En JSON, `items` conserva las fichas por distancia mínima y `steps` las conexiones con su evidencia. Una cita pendiente o ambigua no da acceso a un destino. Dos citas del mismo trabajo dentro del mismo repositorio se pueden seguir en dos saltos con `both`. Compartir trabajo no implica dependencia dirigida.

Salida 0 significa lectura verificada en ese alcance. Una lista sin conexiones visibles no descarta otros impactos. Salida 2 pide comprobar la consulta, catálogo, acceso o versión. Salida 1 indica fallo del servicio, respuesta no verificable o límite local. Los errores se comunican por stderr sin imprimir resultados parciales. Si se supera el límite de recorrido, reduce la profundidad o los campos. Si el proyecto supera el límite del índice de entradas, una consulta solo de salientes deja sin comprobar los consumidores. No la presentes como una verificación completa.

### Selección por campos

Comprueba en `catalog` la capacidad `find` y los identificadores de tu catálogo. Usa `find --stdin` para enviar una selección JSON UTF-8 de hasta 64 KiB. La búsqueda de decisiones por texto `find CONSULTA` conserva su contrato de v1. El modo estructurado requiere un servicio con `POST /v2/find`.

Por ejemplo, si el tipo `service` declara varias rutas por nombre, localizar quién menciona una ruta incluso antes de que exista su ficha.

```sh
python3 recall.py --data lab --project Laboratorio find --stdin --text <<'JSON'
{"types":["service"],"repositories":["norte"],"where":[{"field":"routes","holds":{"type":"route","name":"/drafts"}}]}
JSON
```

Omite `--text` para obtener JSON, que incluye la consulta original. Protege la entrada y el resultado. `types` es obligatorio. Omitir `repositories` incluye también fichas de organización y sin clave. Cada lista admite de 1 a 128 identificadores distintos. Todas las condiciones de `where` deben cumplirse. Hasta 32, con un operador por campo en cada condición. Ejemplos de filtros que dependen del catálogo local.

- `{"field":"active","is":false}` y `{"field":"active","is_not":true}` comparan valores conocidos respetando su tipo. Un valor ausente queda fuera de ambas comparaciones.
- `{"field":"routes","set":true}` pide una o más declaraciones, `{"field":"routes","not_set":true}` pide ninguna. Ambos sirven también en propiedades escalares. El tipo tiene que declarar el campo.
- `holds` busca un literal completo en una lista de referencias. Para buscar en cualquier campo usa `"about":{"type":"route"}`. Añade `"none":true` dentro de `about` para seleccionar quienes podrían declarar ese tipo y carecen de referencias a él. Añade `"literal":{"type":"route","name":"/drafts"}` para exigir una cita concreta. Con literal puedes incluir también quienes carecen de referencias a ese tipo usando `"or_none":true`.

Por defecto se muestran hasta 20 resultados. Indica `"limit":50` para cambiarlo, entre 1 y 100. Si `more` es verdadero queda población sin mostrar. Aumenta el límite o acota los filtros. Los literales son declaraciones del origen. Comprueba el destino mediante `around UUID --direction out --text`. Revisa ámbito y contexto antes de distinguir homónimos. Una retirada del destino puede dejar la cita sin resolver.

Salida 0 indica lectura verificada, incluso si no hay coincidencias visibles. Salida 2 pide revisar la entrada, los permisos o la compatibilidad del servicio. Salida 1 indica fallo de servicio o respuesta no verificable. Los errores se escriben en stderr sin resultados parciales por stdout.
