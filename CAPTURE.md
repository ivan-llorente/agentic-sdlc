# Capturar una microdecisión de un cambio de Git

Este adaptador opcional sirve para un proyecto local de confianza. Extrae una decisión escrita expresamente y propone los archivos que cambiaron en esa revisión. El vínculo solo acredita coincidencia en el cambio. Para capturar una decisión sin Git o sin archivos usa `recall.py propose`.

## Configuración de una vez por proyecto

Una persona revisora publica en el catálogo un concepto de archivo con dos propiedades de texto y una relación desde decision hacia ese concepto cuya descripción declare que ambos aparecen en el mismo cambio. Usa solo una relación con ese significado. Crea un perfil local con los identificadores de tu catálogo. Este ejemplo supone que el catálogo está en versión 2.

```json
{"project":"demo","repository":"org/repo","version":2,"concept":"file","repo_field":"repository","path_field":"path","relation":"changed_together"}
```

Indica la raíz exacta de la copia de trabajo. El adaptador descarta las variables GIT_* heredadas y rechaza subdirectorios. Comprueba que la carpeta de Git corresponde a ese repositorio y que el directorio de datos corresponde al proyecto. El lector local usa el nombre de repositorio que declaraste. La configuración y la huella no acreditan identidad, procedencia ni permisos. El control de proyecto contrasta el nombre con la configuración del cliente local.

## Preparar el cambio

El último párrafo del mensaje del commit tiene exactamente tres líneas. Usa solo texto autorizado para ese repositorio. La decisión debe poder compartirse con todas las personas que vean el commit.

```text
Decision: Conservar la columna de referencia
Reason: El importador instalado en almacén la usa para conciliar pedidos.
Revisit: Al completar la migración del importador.
```

Para las decisiones se admiten revisiones de un padre con 1–16 rutas añadidas o modificadas. El traslado aislado se trata aparte. El lector de Git trabaja con un hash completo. Rechaza lotes con borrados, renombrados detectados como borrado y alta, cambios ambiguos de formato o marcadores ausentes. No inspecciona el contenido de los archivos. Los filtros de nombres y texto cubren algunos indicios de secretos y correos. Revisa manualmente cada campo y cada ruta. Evita copiar la salida en registros compartidos.

## Revisar y enviar

```sh
python3 capture.py --profile perfil.json --git RUTA_REPO --commit SHA_COMPLETO
python3 capture.py --profile perfil.json --git RUTA_REPO --commit SHA_COMPLETO --data DATOS --submit HUELLA
```

El primer comando solo calcula una vista previa local. Una vez revisada, el segundo comprueba su huella, la versión y los tipos y envía propuestas. El texto se transmite al cliente por entrada estándar. Alternativamente, en ambos comandos sustituye `--git RUTA_REPO --commit SHA_COMPLETO` por una redirección de un JSON UTF-8 de hasta 64 KiB. El productor autorizado debe comprobar que es una revisión completa con un padre, que el mensaje es fiel y que los cambios proceden de esa revisión. No incluyas parches.

```json
{"repository":"org/repo","commit":"1111111111111111111111111111111111111111","message":"Decision: Conservar la columna\nReason: La usa el importador.\nRevisit: Tras la migración.","changes":[{"path":"src/export.py","status":"modified"}]}
```

1. Revisar la decisión en la bandeja y los archivos nuevos en Conocimiento. Una identidad ambigua detiene la propuesta. Los estados verify_item y verify_decision indican que se necesita comprobar la visibilidad de las fichas.
2. Repetir el envío con la misma huella tras confirmar los extremos. Verificar los vínculos propuestos por separado y descartar los que no estén justificados. El adaptador solo usa el rol de cliente.
3. Repetir para contrastar visibilidad. verify_link indica que el enlace no se veía al consultar. Comprobar la bandeja y el estado de las fichas. visible describe la lectura realizada. Volver a consultar antes de usar la evidencia.

Se guardan operaciones independientes. Una interrupción puede dejar propuestas parciales. Reanuda el mismo lote con su huella. Las claves de decisión se basan en repositorio y commit, las de archivo en selector y revisión de alta u origen, las de vínculo en origen, selector y relación. Un recibo antiguo no vuelve a activar una retirada. Si cambió el catálogo, la identidad de una ruta o el contenido de un envío anterior, concilia con revisión antes de reintentar. Este piloto no acredita permisos por recurso y no debe usarse con datos sensibles.

## Trasladar un archivo y reutilizar la ruta

Se necesita un Brain con `capabilities.locations`. Los comandos anteriores de vista previa y envío sirven también para un cambio aislado que Git clasifique R100. En ese caso solo se propone el traslado. Comprueba en la vista previa el origen, el destino, la revisión y la fecha declarada por Git. Incluso si el mensaje contiene una microdecisión, ese texto no se envía en el traslado. Para registrarla por separado usa `recall.py propose`. Una copia que conserva el original es otra alta. Un borrado, un traslado con cambios o un lote mixto requieren conciliación manual.

1. Envía la huella del traslado. `verify_move` indica que se recibió un identificador de propuesta. Reenviar con la misma huella recupera el recibo original. Solo la lectura posterior acredita su estado.
2. El revisor local comprueba `moves` en `GET /v2/pending` y contrasta el UUID de `subject`, la ubicación anterior, la fuente, la revisión, el destino y la fecha. Confirma o descarta por `POST /v2/review` con la versión del catálogo, una clave nueva, id y revisión del traslado y estado `confirmed` o `dismissed`. También puede usar Conocimiento → Traslados pendientes en el portal actualizado y comprobar el historial desde la ficha. Nunca compartas la credencial de revisión con la CLI.
3. Consulta el UUID con `python3 recall.py --data DATOS locations --id UUID`. El título original se conserva. Usa la propiedad de ubicación en `values` y su fuente en `location` para reconocer la ruta actual. Reutilizar la ruta liberada genera otra propuesta con otro UUID y requiere su propia revisión.

Para reconstruir una ubicación envía a `recall.py --data DATOS context` un cuerpo como el siguiente. Omite `known_at` para incluir evidencia llegada más tarde. La vigencia se aplica solo a la ubicación. Los permisos actuales y la fecha de confirmación limitan las lecturas, incluidos los vínculos.

    {"subjects":[{"type":"file","values":{"repository":"org/repo","path":"a.txt"}}],"valid_at":"2025-03-09T00:00:00Z","known_at":"2025-03-09T00:00:00Z"}

Si se omitió un traslado, el servicio conserva la última ubicación confirmada. Una nueva alta sobre esa ruta en Git detiene el envío antes de proponer la decisión. Recupera el cambio omitido y contrasta la continuidad. Para una modificación se consulta el último commit de alta de esa ruta en el historial local, sin seguir renombrados. Si su origen difiere de la ubicación confirmada, el adaptador se detiene. Esto puede requerir conciliación en historiales parciales o cuando la primera captura fue una modificación. Los eventos JSON antiguos sin la revisión de alta no permiten ese contraste completo. No infieras continuidad entre ramas ni ante una sustitución dentro de una sola modificación.

Para repetir la prueba con Git y el servidor local ejecuta `python3 -B -m unittest -v test_moves`. Las confirmaciones de la prueba se limitan a datos efímeros.
