@echo off
chcp 65001 > nul
title Sistema de Vigilancias

echo.
echo ╔══════════════════════════════════════════════╗
echo ║     SISTEMA DE VIGILANCIAS - MATEMÁTICAS     ║
echo ╚══════════════════════════════════════════════╝
echo.

:: Ir a la carpeta donde está este archivo .bat
cd /d "%~dp0"

:: ── Crear entorno virtual si no existe ────────────────────────────────────
if not exist "venv\" (
    echo [1/3] Creando entorno virtual de Python...
    python -m venv venv
    if errorlevel 1 (
        echo.
        echo ERROR: No se pudo crear el entorno virtual.
        echo Asegúrate de tener Python 3.9 o superior instalado.
        echo Descárgalo desde: https://www.python.org/downloads/
        echo.
        pause
        exit /b 1
    )
    echo       Entorno virtual creado correctamente.
    echo.
) else (
    echo [INFO] Entorno virtual encontrado.
)

:: ── Activar el entorno virtual ────────────────────────────────────────────
call venv\Scripts\activate.bat

:: ── Instalar/actualizar dependencias ─────────────────────────────────────
echo [2/3] Verificando dependencias...
pip install -q -r requirements.txt
if errorlevel 1 (
    echo.
    echo ERROR: No se pudieron instalar las dependencias.
    echo Verifica tu conexión a internet e intenta de nuevo.
    echo.
    pause
    exit /b 1
)
echo       Dependencias instaladas correctamente.
echo.

:: ── Crear carpeta de datos si no existe ──────────────────────────────────
if not exist "data\" (
    mkdir data
    echo [INFO] Carpeta data\ creada.
)

:: ── Abrir el navegador (con delay para que el servidor inicie) ─────────────
echo [3/3] Iniciando el servidor en http://localhost:8000
echo.
echo ════════════════════════════════════════════════
echo  La aplicación estará disponible en:
echo  http://localhost:8000
echo.
echo  Para detener el sistema presiona Ctrl+C
echo ════════════════════════════════════════════════
echo.

:: Abrir el navegador 2 segundos después de iniciar el servidor
start /b cmd /c "timeout /t 2 /nobreak > nul && start http://localhost:8000"

:: Iniciar el servidor
uvicorn main:app --host 0.0.0.0 --port 8000

echo.
echo [INFO] Servidor detenido.
pause
