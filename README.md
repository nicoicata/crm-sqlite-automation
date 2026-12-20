# Motor CLI de Automatización CRM con SQLite

Sistema modular en **Python** y **SQLite** para gestión de audiencias CRM, calidad de datos y ejecución controlada de campañas de mensajería. Construido con una filosofía *fail-closed* y **prioridad estricta de privacidad y seguridad**:

> **No escribirle a quien no quiere → No duplicar → Control de tasa → Funcionalidad.**

---

## ✨ Características Técnicas

- **Importación idempotente (Excel → SQLite):** generación de huella `SHA1` por registro para evitar duplicados al re-importar archivos históricos.
- **Normalización estricta de teléfonos (`E.164`):** validación explícita para Colombia (`+57` + 10 dígitos válidos); todo dato dudoso se rechaza con motivo trazable.
- **Motor declarativo de filtros SQL:** convierte predicados de audiencia definidos en YAML (`campana.yaml`) en fragmentos SQL parametrizados.
- **Guardas duras en SQL:** `opt_out = 0` y ventanas de *cooldown* se inyectan obligatoriamente a nivel de consulta, independientemente de la configuración YAML.
- **Bitácora *append-only* y commit por mensaje:** `envios` nunca se actualiza ni se elimina; cada evento se registra inmediatamente para reanudación segura ante interrupciones.
- **Simulación por defecto y *circuit breaker*:** enviar realmente exige dos llaves independientes (`--ejecutar` y `estado: activa`); 3 errores reales consecutivos detienen automáticamente la campaña.
- **Sin técnicas de evasión:** respeta ventanas horarias, tandas y límites diarios transparentes.

---

## 🏗️ Arquitectura

```text
├── src/
│   ├── cli.py                  # Interfaz de línea de comandos (importar, base, audiencia, enviar, estado)
│   └── wa/
│       ├── config.py           # Rutas, constantes y configuración
│       ├── telefono.py         # Normalización y validación estricta E.164
│       ├── db.py               # Esquema SQLite relacional y vistas derivadas
│       ├── importar.py         # ETL idempotente Excel → SQLite (SHA1)
│       ├── filtros.py          # Motor declarativo de audiencias SQL
│       ├── campana.py          # Carga y validación de campañas YAML
│       ├── reloj.py            # Ventanas horarias, tandas y pausas
│       ├── selectores.py       # Selectores centralizados de interfaz web
│       ├── navegador.py        # Adaptador Playwright (solo modo visible)
│       ├── enviar.py           # Bucle de envío + circuit breaker
│       ├── respuestas.py       # Lectura de bajas (opt-out)
│       ├── bitacora.py         # Registro JSONL append-only
│       └── reporte.py          # Salidas legibles por CLI
├── campanas/
│   └── ejemplo_reactivacion/   # Campaña 100% ficticia en modo borrador
├── scripts/
│   └── generar_datos_demo.py   # Generador de Excel sintético para pruebas locales
├── tests/
│   └── test_crm_pipeline.py    # Pruebas unitarias de importación, E.164, filtros y guardas SQL
└── requirements.txt
```

---

## ⚡ Inicio Rápido (100% sintético, sin abrir navegador)

```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# Linux/macOS:
# source .venv/bin/activate

pip install -r requirements.txt

# 1. Generar una base Excel 100% sintética (clientes ficticios +5730000000xx)
python scripts/generar_datos_demo.py

# 2. Importar de forma idempotente a SQLite
python src/cli.py importar

# 3. Revisar resumen y audiencia simulada
python src/cli.py base
python src/cli.py validar ejemplo_reactivacion
python src/cli.py audiencia ejemplo_reactivacion

# 4. Ejecutar en modo SIMULACIÓN (por defecto, no envía nada)
python src/cli.py enviar ejemplo_reactivacion

# 5. Correr pruebas automatizadas
python -m unittest discover -s tests -v
```

---

## 🔒 Aviso de Privacidad

Este repositorio **no contiene datos reales** de clientes, teléfonos, bases `.db`, bitácoras `.jsonl` ni perfiles de navegador. Todos los ejemplos y pruebas utilizan exclusivamente registros sintéticos generados localmente.

---

## 🛠️ Stack Tecnológico

`Python` · `SQLite` · `SQL` · `Pandas` · `OpenPyXL` · `PyYAML` · `Playwright` · `unittest`

---

## 📄 Licencia

Distribuido bajo licencia **MIT** (ver [LICENSE](LICENSE)).
