#!/usr/bin/env bash
# Pruebas del componente: la política y las herramientas sin motor (cualquier sistema) y, contra una copia fijada del motor
# (git archive de MOTOR_REF), el cargador real y cada costura. Esa parte necesita Linux y las dependencias del motor en PYTHON.
#   MOTOR_REPO=<clon de motor-chat> MOTOR_REF=<tag o commit exacto> PYTHON=<python con requirements.txt> bash scripts/test.sh
set -euo pipefail
RAIZ=$(cd "$(dirname "$0")/.." && pwd)
MOTOR=${MOTOR_REPO:?indicar MOTOR_REPO}
REF=${MOTOR_REF:?indicar MOTOR_REF exacta}
PY=${PYTHON:-python3}
PY=$(command -v "$PY")
PYBIN=$(dirname "$PY")
RUN=$(mktemp -d)
trap 'rm -rf "$RUN"' EXIT
(
  cd "$RAIZ"
  PYTHONDONTWRITEBYTECODE=1 "$PY" -B -m unittest discover -s tests -p 'test_*.py'
)
mkdir -p "$RUN/motor" "$RUN/plugin"
git -C "$MOTOR" archive "$REF" | tar -x -C "$RUN/motor"
cp -R "$RAIZ/plugin/scripts_kb" "$RUN/plugin/"
cp "$RAIZ"/tests_motor/test_*_plugin.py "$RUN/motor/tests/"
"$PY" -I -B "$RUN/motor/scripts/verificar_identificadores.py" --tree "$RAIZ" --manifest "$RUN/motor/scripts/identificadores.hashes.json"
echo "motor: $REF $(git -C "$MOTOR" rev-parse "$REF^{commit}") ($(tr -d '[:space:]' < "$RUN/motor/VERSION"))"
for ARCHIVO in "$RAIZ"/tests_motor/test_*_plugin.py; do
  SUITE=$(basename "$ARCHIVO" .py)
  mkdir -p "$RUN/$SUITE/data" "$RUN/$SUITE/ws" "$RUN/$SUITE/base" "$RUN/$SUITE/home"
  (
    cd "$RUN/motor"
    env -i PATH="$PYBIN:$PATH" LANG=C.UTF-8 HOME="$RUN/$SUITE/home" TMPDIR="$RUN/$SUITE" \
      PYTHONPATH="$RUN/motor:$RUN/motor/tests" \
      DATA_DIR="$RUN/$SUITE/data" WORKSPACES_DIR="$RUN/$SUITE/ws" BASELINE_DIR="$RUN/$SUITE/base" \
      MODO_IDENTIDAD=pin SCRIPTS_KB_PLUGIN_DIR="$RUN/plugin" PYTHONDONTWRITEBYTECODE=1 \
      timeout 300 "$PY" -m unittest -v "tests.$SUITE"
  )
done
