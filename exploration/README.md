# Reabrir una exploración

Para comparar la lectura directa y el informe con Soporte, consulta la [guía del ejercicio](ejercicio.md).

Desde la raíz del repositorio, con Python 3.11 o posterior y su biblioteca estándar, ejecuta cada ejemplo en un proceso nuevo.

```sh
python3 -B -m exploration plataforma
python3 -B -m exploration soporte
python3 -B -m exploration guia
python3 -B -m exploration fallo
python3 -B -m unittest discover -s exploration
```

| Ejemplo sintético | Qué comprobar en el JSON |
|---|---|
| `plataforma` | «Guardar» en Editor y en Preferencias tiene significados distintos. |
| `soporte` | La guía promete continuidad, el editor escribe localmente y el contrato describe el guardado. La pregunta sigue pendiente. |
| `guia` | Se mantiene la promesa y una comprobación útil. El informe no menciona otras fuentes. |
| `fallo` | Se devuelve solo `{"estado": "no_disponible"}` y el proceso termina con código 1. |

Empieza por `preguntas`. En Presupuestos, Soporte puede crear un borrador de prueba, abrir la misma cuenta en otro dispositivo y comparar el identificador y el contenido. Incluso una escritura remota deja pendiente la recuperación. Cada tramo enlaza mediante `citas` con las `evidencias` de `fuentes`, donde se puede leer el texto. Una fecha anterior identifica el respaldo conservado tras una lectura incompleta. La cobertura se refiere a cada fuente y ámbito consultados.

## Cómo se construye

* [domain.py](domain.py) ordena las lecturas dentro de cada fuente y ámbito por corte entero. La revisión identifica contenido inmutable. La clave del elemento distingue identidades aunque coincida el nombre. Si una revisión discrepa consigo misma, se señala el conflicto sin desempatar por orden ni rescatar una versión anterior para esa clave.
* `completa` establece el límite de búsqueda hacia atrás, incluso si trae cero elementos. `recortada` solo aporta testigos. `fallida` y `formato_desconocido` no aportan testigos. Los resultados anteriores autorizados se fechan y se marcan. No se deduce unicidad. Las copias comparten un identificador de procedencia opaco suministrado por el proveedor. `origenes_distintos` cuenta esos grupos en los tramos visibles.
* [application.py](application.py) define el puerto `Provider`. El host fija organización, audiencia y propósito en `Request`. En cada llamada a `reopen`, el proveedor de confianza entrega una vista nueva, inmutable y autorizada para ese encargo. Debe incluir solo revisiones enumerables y legibles, con el historial necesario para interpretar las retiradas. Si no puede establecerlo debe abstenerse. Justo antes de devolver el resultado se exige confirmación explícita de la vigencia de la vista entera. Un cambio o fallo descarta la respuesta.
* [synthetic.py](synthetic.py) simula permisos por encargo, fuente, ámbito, revisión y corte. Exige ambos permisos expresos. El host aporta por separado los mandatos de interpretación. [example.py](example.py) contiene los datos ficticios y [__main__.py](__main__.py) conecta el ejemplo.

### Verificar la retirada de una revisión

El proveedor conoce el historial íntegro por fuente y ámbito. Una lectura completa sustituye los cortes anteriores incluso si se pierde el permiso de consultarla. El proveedor excluye el historial sustituido por esa lectura antes de entregar la vista. No envía marcas de cortes ocultos. El dominio conserva los reintentos visibles para detectar desacuerdos sobre la misma revisión. Si el proveedor no puede acreditar el límite de sustitución, debe abstenerse.

```sh
python3 -B -m unittest exploration.test_application.Access.test_revoked_complete_reading_cannot_restore_replaced_history
```

La prueba retira acceso a un vaciado situado entre una guía y un fallo. Compara el JSON íntegro con el obtenido al preparar la vista directamente sin la guía sustituida ni el vaciado. Repite con las lecturas invertidas y con un testigo parcial posterior, otro ámbito y otra fuente.

### Comprobar un adaptador de prueba

Antes de incorporar un proveedor, Plataforma puede ejecutar el [banco local](conformance.py) con una fábrica de confianza. Desde la raíz, este ejemplo usa el proveedor sintético. El primer comando comprueba también que el banco rechaza los [dobles defectuosos](test_conformance.py).

```sh
python3 -B -m unittest -v exploration.test_conformance
python3 -B - <<'PY'
from exploration.conformance import verify
from exploration.synthetic import Synthetic

fallos = verify(Synthetic)
print(", ".join(fallos) if fallos else "Casos locales superados")
raise SystemExit(1 if fallos else 0)
PY
```

Para probar otra implementación, sustituye la importación y pasa tu fábrica a `verify`. Recibe por posición tres tuplas de `Reading`, `Mandate` y `Grant`, en ese orden. Cada llamada crea una instancia aislada que implementa `Provider`. El banco cambia los permisos y mandatos de esa instancia asignando nuevas tuplas a `grants` y `questions`. Si el adaptador usa otra representación, traduce estas asignaciones en una envoltura de prueba. Tanto `open` como `current` deben consultar el estado actualizado. Estos dos atributos forman parte únicamente del montaje de prueba.

El banco compara la salida completa de `reopen` con la obtenida al entregarle directamente las lecturas y preguntas esperadas. La referencia comparte el motor del informe y prescinde del filtro del adaptador. Se comprueban textos, citas, deducciones, recuentos y orden. Cada código devuelto indica un caso fallido.

| Código | Qué revisar |
|---|---|
| `control` | Con autorización completa deben aparecer tres fuentes, una inferencia con tres citas y una pregunta que depende del contrato. |
| `encargo` | Reutilizar la instancia al cambiar de audiencia, propósito u organización debe respetar los permisos y textos de cada encargo. |
| `retirada`, `lectura`, `enumeracion` | Al retirar el permiso o denegar uno de sus componentes quedan solo la guía, el editor y los hallazgos independientes. |
| `lectura_deniega_antes`, `lectura_deniega_despues`, `enumeracion_deniega_antes`, `enumeracion_deniega_despues` | Para el mismo encargo, fuente, ámbito, revisión y corte, la denegación prevalece aunque aparezca antes o después de la concesión. Tanto al iniciar como al actualizar los permisos se mantienen la guía y el editor, sin el contrato ni sus deducciones. |
| `vaciado`, `vaciado_fallo`, `vaciado_parcial` | Ocultar el vaciado completo y después permitir ver un fallo conserva la retirada. Se comprueban también un testigo parcial posterior, otro ámbito y otra fuente, incluso desde una instancia nueva. |
| `solo_fallo` | Sin vaciado, un fallo conserva el testigo anterior autorizado con su antigüedad. |
| `vigencia_permiso`, `vigencia_mandato` | Si se retira un permiso o un mandato justo antes de confirmar la vista, solo se entrega `no_disponible`. La siguiente apertura debe reflejar el cambio. |

Si aparece algún código o se interrumpe la prueba, detén la incorporación del adaptador y repite el banco tras corregirlo. El banco omite mensajes de excepción y contenido del informe. Ejecuta solo código local de confianza, sin registros propios, servicios, credenciales ni datos personales. El banco no aísla el código de la fábrica. Superarlo acredita estos ejemplos observables. Quedan pendientes la seguridad y la concurrencia en el entorno real, la comprobación de los historiales de origen y la validación con Soporte.

### Ensayar cambios de acceso durante la entrega

[SnapshotProvider](snapshot.py) es un segundo adaptador en memoria. Comparte las fichas de prueba `Grant` y `Mandate` con el banco. Calcula su propia vista y deja la síntesis en `reopen`. Desde la raíz, ejecuta las [pruebas del adaptador](test_snapshot.py), que incluyen `verify(SnapshotProvider)` y la carga en orden inverso.

```sh
python3 -B -m unittest -v exploration.test_snapshot
```

El host de confianza fija el historial completo al crear cada instancia. Para cambiar el encargo y sus permisos juntos, lee primero la revisión y prepara dos colecciones completas y estables para la misma instancia. Por ejemplo, así se retiran todos los accesos de una vez.

```python
base = proveedor.revision
nueva = proveedor.renew(base, questions=(), grants=())
```

La revisión empieza en cero. Durante la preparación sigue vigente la pareja anterior. Al publicar se comprueba de nuevo la revisión y las dos colecciones cambian juntas. Cada publicación avanza una revisión aunque los valores coincidan. Si la revisión de partida es obsoleta, `renew` lanza `RuntimeError` y conserva el estado más reciente, incluso si el lote obsoleto falló. El host debe volver a cotejar la autoridad y reconstruir el lote antes de reintentar. No basta con copiar el número nuevo.

Si la revisión sigue vigente y falla la lectura o la validación estructural de un lote, `renew` lanza `ValueError`, avanza la revisión y deja el acceso suspendido. Invalida los tokens previos y descarta ambas colecciones. `reopen` devuelve `no_disponible`. Solo una renovación completa válida sobre la revisión actual permite reabrir. Las asignaciones individuales a `grants` o `questions` siguen disponibles en estado activo y cada una publica su propia revisión. Se reservan para cambios independientes del banco. Si una de ellas falla, el host debe detener la entrega.

El host acredita que ambas colecciones corresponden a una misma decisión, controla todos los escritores y responde del significado de los mandatos y de la validez de las referencias. El adaptador comprueba la estructura de las fichas y la versión local. Si el acceso anterior debe cesar antes de preparar el lote, el host debe suspender las entregas desde ese momento. Para sustituir el historial debe retirar el proveedor anterior y crear otro. Las copias existentes son independientes. Ante una exposición, detener la entrega y retirar la vía combinada hasta repetir los controles.

Al abrir, el adaptador registra un token opaco para esa instancia, encargo y revisión. Si el host retira y restaura un permiso o mandato antes de la comprobación, `reopen` devuelve solo `no_disponible`. Hay que volver a abrir. Los controles comprueban también que una denegación prevalece en ambos órdenes y que ocultar un vaciado seguido de fallo no recupera datos retirados.

El bloqueo local protege la captura de la revisión y su comprobación. La confirmación solo vale en el instante de comprobar. El ejercicio usa datos ficticios en un proceso de confianza. Quedan fuera la autenticación, el aislamiento entre procesos, los cambios posteriores a la confirmación, la entrega distribuida y la validación con Soporte. Ante cualquier fallo, detener la incorporación y repetir las pruebas tras corregirlo. El ejemplo de terminal sigue usando el proveedor original.

### Renovar desde una sola decisión de acceso

[DecisionHost](decisions.py) ofrece el mismo puerto de lectura con una fuente local de decisiones completas. Plataforma prepara de antemano un catálogo sintético de parejas autorizadas. Solo el responsable de la fuente elige la entrada vigente o la retira. El proceso que renueva recibe la emisión completa. Soporte recibe únicamente el informe de su encargo.

Desde la raíz, ejecuta las [pruebas de procedencia](test_decisions.py) y este ejemplo.

```sh
python3 -B -m unittest -v exploration.test_decisions
python3 -B - <<'PY'
from exploration.application import reopen
from exploration.decisions import AccessDecision, DecisionHost
from exploration.example import DRAFT, GUIDE, SUPPORT
from exploration.synthetic import Grant, Mandate

permiso = Grant(SUPPORT, GUIDE.source, GUIDE.scope, GUIDE.revision, GUIDE.cut, True, True)
entrada = AccessDecision(7, (Mandate(SUPPORT, DRAFT),), (permiso,))
host = DecisionHost((GUIDE,), {"guia": entrada})
emitida = host.issue(0, "guia")
vigente = host.renew(1, emitida)
assert reopen(SUPPORT, host)["estado"] == "preliminar"
host.withdraw(vigente)
assert reopen(SUPPORT, host) == {"estado": "no_disponible"}
PY
```

La versión de una ficha puede repetirse. Cada `issue` crea una identidad nueva y retira inmediatamente la entrega anterior. Para renovar se exige esa misma emisión vigente de esa instancia. El proveedor toma ambos conjuntos del catálogo. Una copia, una pareja recompuesta o una emisión anterior fallan aunque coincidan versiones y valores. Volver a elegir una entrada retirada tampoco recupera sus tokens.

La revisión del host empieza en cero y avanza con cada operación de escritura sobre la revisión vigente. Una revisión obsoleta produce `RuntimeError` sin afectar al ganador. Una clave desconocida o una decisión inválida sobre la revisión vigente producen `ValueError`, retiran la autoridad y suspenden la entrega. Para recuperar el acceso, el responsable vuelve a comprobar la decisión, emite una entrada autorizada sobre la revisión actual y la renueva. Se exige una nueva apertura.

La prueba presupone un proceso de confianza. El host garantiza que cada entrada inicial corresponde a una decisión íntegra, mantiene el historial, restringe los escritores y refleja toda retirada a tiempo. Debe usar esta instancia para abrir y confirmar cada entrega, sin vías paralelas con el proveedor de prueba anterior. La identidad solo vale en memoria. Ante una exposición, detener la entrega, retirar esta vía y avisar al responsable.

### Retirada entre apertura y entrega en dos procesos locales

Ejecuta el [ensayo de relevo](test_handoff.py) desde la raíz.

```sh
python3 -B -m unittest -v exploration.test_handoff
```

Un proceso nuevo mantiene `DecisionHost` mediante [RetainedDecision](decisions.py) y calcula el informe con `reopen`. Antes del cotejo de acceso comunica solo una referencia aleatoria de un uso. La vista, el token y el informe pendiente permanecen en ese proceso. El otro proceso dirige el ensayo y examina las respuestas completas del canal.

El ensayo puede pedir la entrega directamente o detenerla tras el cotejo de `reopen` con `check`. En este último caso el proceso de la autoridad responde únicamente con un acuse (`None`). El ensayo puede retirar el permiso y esperar la confirmación antes de solicitar el envío. En ambas vías, la autoridad vuelve a comprobar la referencia, el encargo y el token original al enviar. Un único escritor procesa las órdenes en serie. Desde esa última comprobación hasta el envío al canal no se procesa ninguna otra orden.

* Si la autoridad aplica primero la retirada, aunque haya terminado el cotejo, el receptor obtiene solo `{"estado": "no_disponible"}`. Restaurar los mismos datos antes del envío tampoco habilita el informe pendiente. Cada intento consume la apertura, incluso con una referencia equivocada u otra organización, audiencia o propósito.
* Si la autoridad envía primero, la copia coincide con el informe de referencia. Una retirada posterior bloquea nuevas aperturas y deja intacta la copia ya entregada. El orden depende de cuándo procesa la autoridad cada orden. Una retirada en cola aún no se ha aplicado.
* Si la autoridad termina antes del envío, el receptor cierra el canal y se abstiene. Al reiniciarla, la referencia anterior falla incluso cuando ya hay otra apertura pendiente. Para recuperar el informe hay que abrir de nuevo con permiso vigente.

### Comprobar la retirada después de reiniciar

El responsable del ensayo autoriza una sola decisión de catálogo fijo en un directorio temporal privado antes del primer arranque. Cada proceso lee el mismo archivo. Solo admite el contenido exacto de la concesión y vuelve a comprobarlo al abrir, cotejar y liberar. Si falta, está dañado o falla la lectura, se suspende la entrega y se invalidan las aperturas. El arranque nunca crea ni repara el archivo.

Al recibir `withdraw`, el escritor suspende el acceso, sincroniza el nuevo archivo y sustituye el anterior en el mismo directorio antes de confirmar. La prueba termina el proceso tras el acuse y verifica que la retirada sigue vigente al reiniciar. Solo el responsable puede ordenar `restore` tras comprobar el permiso. Esa renovación expresa exige otra apertura, incluso con los mismos datos. La prueba elimina el directorio al terminar.

Si falla una escritura, la autoridad responde `no_disponible` y mantiene suspendida la entrega en ese proceso. Si falta el acuse, detener el ensayo y comprobar la decisión con el responsable antes de reiniciar. Podría seguir guardada la concesión anterior. Reponer una copia antigua válida también puede reabrir el acceso. El ensayo carece de una referencia independiente para detectar esa restauración. Se presupone un sistema de archivos local de confianza con sustitución atómica, un único escritor y un solo proceso de autoridad vivo. No se cubren cortes de alimentación, cambios externos concurrentes ni sustituciones del catálogo.

Ambos procesos son de confianza. Solo el ensayo controla las órdenes, incluidas las de renovación, y el canal privado de Python. No se debe aceptar tráfico de terceros ni dar esos controles a Soporte. La garantía depende de ese escritor único y termina al enviar. Quedan fuera la autenticación, el aislamiento real, las caídas durante la transmisión y la entrega distribuida. Sigue pendiente contrastar el resultado con Soporte. Ante una exposición, suspender la entrega, retirar el ejemplo y avisar al responsable.

### Restaurar una copia anterior a la retirada

Desde la raíz, compara el control de un solo archivo con el ensayo de dos registros.

```sh
python3 -B -m unittest -v exploration.test_handoff.Handoff.test_control_old_single_file_reactivates_delivery exploration.test_handoff.Recovery exploration.test_decisions.RecoveryRules
```

En el control, reponer la concesión antigua después del acuse de retirada permite recibir de nuevo el informe completo. En el segundo ensayo, el responsable guarda la revisión vigente fuera del directorio que se restaura. [VerifiedRecord](decisions.py) exige que la copia local y esa referencia independiente acrediten la misma concesión. También comprueba que siga siendo la revisión de la apertura al cotejar y justo antes de liberar. Una retirada, una discrepancia o una lectura fallida suspende la entrega. El receptor obtiene solo `{"estado": "no_disponible"}`.

El catálogo sigue fijo. Cada cambio avanza la revisión de entrega, aunque el contenido sea idéntico. Al retirar se actualiza primero la autoridad. Al renovar se prepara primero la copia local. El escritor relee ambos registros antes del acuse. Una escritura parcial exige conciliar con el titular antes de continuar. Nunca se reconstruye la autoridad a partir de la copia. Con una referencia vigente y tras verificar el permiso, el titular puede ordenar `restore` y Soporte debe abrir de nuevo.

**Límite comprobado.** Al restaurar juntos ambos archivos antiguos y reiniciar, vuelven a coincidir y se entrega el informe. Los dos directorios temporales simulan recuperaciones separadas en una misma máquina. Solo se cubre la reposición de la copia local con autoridad intacta, un escritor y las pausas controladas del ensayo. La prueba no acredita protección ante manipulación, restauración conjunta ni acceso a un servicio real.

**Contraste pendiente con Soporte.** Entregar una copia sintética y dejar otra solicitud a la espera. Retirar el permiso, reponer la copia local antigua y reiniciar. Pedir a Soporte que intente continuar y explique qué conserva y a quién acudir. Comprobar que distingue el informe ya recibido de una entrega nueva, que el intento pendiente no revela contenido y que tras la renovación solo funciona una apertura nueva.

### Consultar la vigencia en otro proceso

```sh
python3 -B -m unittest -v exploration.test_handoff.Recovery exploration.test_handoff.IndependentRecovery
```

El primer grupo lee ambos archivos directamente. El segundo repite los mismos casos con un tercer proceso que custodia la referencia. El proceso de entrega recibe solo su copia y un canal privado hacia ese proceso. Cada respuesta debe corresponder al identificador de catálogo y a la consulta en curso. El mismo `VerifiedRecord` coteja la revisión al abrir y antes de enviar. Retirar tras el cotejo, cambiar la revisión o detener el proceso de vigencia bloquea la entrega pendiente. La copia ya recibida sigue en manos del destinatario.

Una caída impide consultar la referencia. Por sí sola no revoca una concesión guardada. El ensayo reinicia con el archivo intacto, renueva expresamente y exige otra apertura. Restaurar los dos archivos antiguos aún puede reactivar el acceso. Se presupone un escritor, procesos locales de confianza y cambios en las pausas indicadas. El canal de Python no admite terceros. No hay aislamiento del sistema de archivos ni garantía distribuida entre la última consulta y el envío.

Queda pendiente repetir el contraste con Soporte real. Añadir una interrupción tras el cotejo y comprobar que Soporte conserva la primera copia, se abstiene de interpretar la caída como una retirada confirmada y solicita al titular verificar el permiso antes de volver a abrir.

## Añadir una pregunta

El integrador prepara una `Question` con ámbito, clave, pregunta, objetivo, próxima comprobación, responsable posible y enlaces. El `Mandate` autoriza sus textos para un encargo concreto. Si dependen de otras evidencias, hay que declarar **todas** en `requires`. Si falta alguna o ha quedado desactualizada, se omite esa propuesta. Una tupla vacía significa que los textos están autorizados por derecho propio. Siempre se exige al menos un enlace respaldado.

Cada `Link` describe un tramo y enumera todas las referencias que lo sostienen. Una referencia identifica fuente, ámbito, revisión y clave. Los enlaces incompletos quedan fuera del cálculo. Las inferencias requieren citas del corte actual. Dos asignaciones incompatibles del mismo conjunto de referencias producen una ambigüedad explícita.

Solo un `ensayo` vigente marcado por el integrador con `for_goal=True` puede respaldar o refutar el objetivo. Un resultado `positivo` lo respalda en ese ámbito, un `negativo` aporta un contraejemplo y la presencia de ambos en testimonios distintos produce conflicto. Sin resultado válido la cuestión queda pendiente. Un contrato o una coincidencia de nombres nunca bastan.

## Límites

Los perfiles de la demostración son datos de prueba que cualquiera puede ejecutar. No hay autenticación, aislamiento empresarial ni extracción automática. Se presupone un integrador de confianza que acredita identidades, procedencia, cobertura, dependencias y pertinencia de los ensayos. Los textos importados son evidencia, carecen de autoridad para conceder permisos o aprobar normas. El paquete no conserva informes, no modifica conocimiento ni requiere red, Git o un proveedor externo. Para desconectarlo basta con dejar de invocarlo.
