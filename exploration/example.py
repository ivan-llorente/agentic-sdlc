"""Fictitious evidence and trusted interpretation supplied by the example host."""
from .application import Request
from .domain import Item, Link, Question, Reading, Ref
from .synthetic import Grant, Mandate, Synthetic


PLATFORM = Request("Taller", "Plataforma", "investigar borradores")
SUPPORT = Request("Taller", "Soporte", "investigar borradores")

GUIDE_ONLY = Request("Taller", "Soporte", "consultar la guía")

GUIDE = Reading("Ayuda", "Presupuestos", "3", 1, "2026-03-01", "completa", (
    Item("continuar", "Continuar", "Puedes retomar tu borrador en otro dispositivo con la misma cuenta.",
         "Guía de uso §2", "manual"),))
EDITOR = Reading("Web", "Editor", "84", 2, "2026-03-02", "completa", (
    Item("guardar", "Guardar", "El editor conserva una copia en el navegador actual.",
         "editor/borradores.js#guardar", "implementación"),))
SETTINGS = Reading("Web", "Preferencias", "84", 2, "2026-03-02", "completa", (
    Item("guardar", "Guardar", "Se conserva la selección de idioma.",
         "preferencias/idioma.js#guardar", "idioma"),))
API = Reading("Borradores", "Contrato", "27", 3, "2026-03-03", "completa", (
    Item("guardar", "Guardar", "Se declara una operación de guardado por cuenta.",
         "contrato.yaml#/guardar", "especificación"),))


def ref(reading):
    return Ref(reading.source, reading.scope, reading.revision, reading.items[0].key)


DRAFT = Question(
    "Presupuestos", "continuidad", "¿Puedo continuar el mismo borrador en otro dispositivo?",
    "Recuperación del mismo borrador con la misma cuenta en otro dispositivo",
    "Guardar un borrador de prueba, abrir la misma cuenta en un segundo dispositivo "
    "y comparar el identificador y el contenido. Anotar versión y resultado.",
    "Soporte con una cuenta de prueba", (
        Link((ref(GUIDE),), "La guía promete continuidad por cuenta.", "documentado"),
        Link((ref(EDITOR),), "El editor guarda una copia local.", "observado"),
        Link((ref(API),), "El contrato declara guardado por cuenta.", "contrato"),
        Link((ref(GUIDE), ref(EDITOR), ref(API)),
             "Ni la copia local ni el contrato acreditan la recuperación anunciada. "
             "Incluso una escritura remota dejaría por verificar la lectura.", "inferencia"),
    ))
LANGUAGE = Question(
    "Preferencias", "idioma", "¿Qué guarda esta acción?",
    "Persistencia del idioma al volver a abrir las preferencias",
    "Cambiar el idioma y volver a abrir las preferencias.", "QA", (
        Link((ref(SETTINGS),), "Aquí se guarda el idioma elegido.", "observado"),
    ))


def provider():
    return Synthetic(
        (GUIDE, EDITOR, SETTINGS, API),
        (Mandate(PLATFORM, DRAFT), Mandate(PLATFORM, LANGUAGE), Mandate(SUPPORT, DRAFT),
         Mandate(GUIDE_ONLY, DRAFT)),
        (Grant(PLATFORM, "Ayuda", "Presupuestos", "3", 1, True, True),
         Grant(PLATFORM, "Web", "Editor", "84", 2, True, True),
         Grant(PLATFORM, "Web", "Preferencias", "84", 2, True, True),
         Grant(PLATFORM, "Borradores", "Contrato", "27", 3, True, True),
         Grant(SUPPORT, "Ayuda", "Presupuestos", "3", 1, True, True),
         Grant(SUPPORT, "Web", "Editor", "84", 2, True, True),
         Grant(SUPPORT, "Borradores", "Contrato", "27", 3, True, True),
         Grant(GUIDE_ONLY, "Ayuda", "Presupuestos", "3", 1, True, True)))
