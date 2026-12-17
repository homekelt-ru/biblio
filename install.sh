#!/usr/bin/env bash
# =============================================================================
#  Biblio — установка одним файлом
#  Ставит/запускает веб-библиотеку Biblio в Docker.
#
#  Быстрый старт:
#    curl -fsSL https://raw.githubusercontent.com/homekelt-ru/biblio/main/install.sh | sudo bash -s -- --library /var/calibre
#
#  Или локально:
#    sudo ./install.sh --library /var/calibre [--port 8084] [--dir /opt/calibre] [--yes]
# =============================================================================
set -euo pipefail

REPO_URL="https://github.com/homekelt-ru/biblio.git"
TARBALL_URL="https://github.com/homekelt-ru/biblio/archive/refs/heads/main.tar.gz"
APP_NAME="Biblio"

INSTALL_DIR="/opt/calibre"
LIBRARY_DIR="/var/calibre"
PORT="8084"
ASSUME_YES=0

# ---------- вывод ----------
log()  { printf '\033[1;35m▸\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m✔\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31m✖ %s\033[0m\n' "$*" >&2; exit 1; }

usage() {
  cat <<EOF
Biblio — установка в один файл

Использование:
  sudo ./install.sh [опции]
  curl -fsSL https://raw.githubusercontent.com/homekelt-ru/biblio/main/install.sh \\
    | sudo bash -s -- [опции]

Опции:
  -l, --library PATH   Папка библиотеки Calibre (где лежит metadata.db)   [по умолчанию: /var/calibre]
  -p, --port PORT      Порт веб-интерфейса                                 [по умолчанию: 8084]
  -d, --dir PATH       Куда установить приложение                          [по умолчанию: /opt/calibre]
  -y, --yes            Без интерактивных вопросов
  -h, --help           Показать эту справку

Примеры:
  sudo ./install.sh --library /mnt/calibre --port 8084
  sudo ./install.sh -l /mnt/nas/books -y
EOF
}

# ---------- аргументы ----------
while [ $# -gt 0 ]; do
  case "$1" in
    -l|--library) LIBRARY_DIR="${2:?нужен путь}"; shift 2 ;;
    -p|--port)    PORT="${2:?нужен порт}"; shift 2 ;;
    -d|--dir)     INSTALL_DIR="${2:?нужен путь}"; shift 2 ;;
    -y|--yes)     ASSUME_YES=1; shift ;;
    -h|--help)    usage; exit 0 ;;
    *) die "Неизвестный аргумент: $1 (см. --help)" ;;
  esac
done

# ---------- проверки окружения ----------
if [ "$(id -u)" -ne 0 ]; then
  die "Запустите установщик через sudo (нужны права на установку Docker и запись в $INSTALL_DIR)."
fi

command -v curl >/dev/null 2>&1 || die "Не найден curl. Установите его и повторите."

# Интерактивный режим (только если терминал и не -y и stdin — это tty, а не curl|bash)
if [ "$ASSUME_YES" -eq 0 ] && [ -t 0 ] && [ -t 1 ]; then
  echo
  echo "  Установка Biblio"
  echo "  ─────────────────"
  read -r -p "  Папка библиотеки Calibre [$LIBRARY_DIR]: " ans
  [ -n "${ans:-}" ] && LIBRARY_DIR="$ans"
  read -r -p "  Порт [$PORT]: " ans
  [ -n "${ans:-}" ] && PORT="$ans"
  read -r -p "  Папка установки [$INSTALL_DIR]: " ans
  [ -n "${ans:-}" ] && INSTALL_DIR="$ans"
  echo
fi

case "$PORT" in (''|*[!0-9]*) die "Порт должен быть числом: $PORT" ;; esac

# ---------- библиотека ----------
mkdir -p "$LIBRARY_DIR" || die "Не могу создать папку библиотеки: $LIBRARY_DIR"
LIBRARY_DIR="$(cd "$LIBRARY_DIR" && pwd)"
if [ -f "$LIBRARY_DIR/metadata.db" ]; then
  ok "Библиотека найдена: $LIBRARY_DIR/metadata.db"
else
  warn "В $LIBRARY_DIR нет metadata.db — библиотека будет пустой, пока вы не положите туда Calibre-библиотеку."
fi

# ---------- Docker ----------
if ! command -v docker >/dev/null 2>&1; then
  warn "Docker не установлен."
  install_docker=1
  if [ "$ASSUME_YES" -eq 0 ] && [ -t 0 ]; then
    read -r -p "  Установить Docker сейчас через get.docker.com? [Y/n]: " ans
    case "${ans:-Y}" in [nN]*) install_docker=0 ;; esac
  fi
  [ "$install_docker" -eq 1 ] || die "Docker обязателен. Установите его и запустите скрипт снова."
  log "Устанавливаю Docker…"
  curl -fsSL https://get.docker.com -o /tmp/get-docker.sh
  sh /tmp/get-docker.sh
  systemctl enable --now docker >/dev/null 2>&1 || true
  ok "Docker установлен"
fi

if ! docker compose version >/dev/null 2>&1; then
  die "Не найден плагин 'docker compose'. Установите docker-compose-plugin и повторите."
fi

# ---------- скачивание проекта ----------
log "Устанавливаю Biblio в $INSTALL_DIR"
mkdir -p "$INSTALL_DIR"
cd "$INSTALL_DIR"

if [ -f "$INSTALL_DIR/Dockerfile" ]; then
  if [ -d "$INSTALL_DIR/.git" ] && command -v git >/dev/null 2>&1; then
    log "Обновляю существующую установку (git fetch + reset)…"
    git -C "$INSTALL_DIR" fetch -q origin || warn "git fetch не удался — продолжаю с текущими файлами."
    git -C "$INSTALL_DIR" reset -q --hard "@{u}" 2>/dev/null \
      || git -C "$INSTALL_DIR" reset -q --hard origin/main 2>/dev/null \
      || warn "Не удалось обновить через git, продолжаю с текущими файлами."
  else
    log "Обновляю файлы из архива…"
    curl -fsSL "$TARBALL_URL" | tar -xz --strip-components=1 -C "$INSTALL_DIR" \
      || warn "Не удалось скачать архив — продолжаю с текущими файлами."
  fi
elif [ -z "$(ls -A "$INSTALL_DIR")" ]; then
  if command -v git >/dev/null 2>&1; then
    log "Клонирую репозиторий…"
    git clone --depth 1 "$REPO_URL" "$INSTALL_DIR"
  else
    log "Скачиваю архив…"
    curl -fsSL "$TARBALL_URL" | tar -xz --strip-components=1 -C "$INSTALL_DIR"
  fi
else
  die "Папка $INSTALL_DIR не пуста и не похожа на установку Biblio. Укажите другой --dir."
fi

[ -f "$INSTALL_DIR/Dockerfile" ] || die "Не удалось получить файлы проекта (нет Dockerfile)."

# ---------- docker-compose.yml ----------
TZ_DETECTED="$(cat /etc/timezone 2>/dev/null || true)"
if [ -z "$TZ_DETECTED" ] && command -v timedatectl >/dev/null 2>&1; then
  TZ_DETECTED="$(timedatectl show -p Timezone --value 2>/dev/null || true)"
fi
[ -n "$TZ_DETECTED" ] || TZ_DETECTED="Europe/Moscow"

log "Пишу docker-compose.yml (библиотека: $LIBRARY_DIR → /books, порт: $PORT)"
cat > "$INSTALL_DIR/docker-compose.yml" <<EOF
services:
  biblio:
    build: .
    container_name: calibre-lite
    environment:
      - TZ=${TZ_DETECTED}
      - LIBRARY_PATH=/books
      - CONFIG_DIR=/config
      - APP_NAME=${APP_NAME}
    volumes:
      - ${INSTALL_DIR}/config:/config
      - ${LIBRARY_DIR}:/books
    ports:
      - "${PORT}:8084"
    restart: unless-stopped
EOF

# ---------- сборка и запуск ----------
log "Собираю и запускаю контейнер (первый раз ~1–2 минуты)…"
docker compose -f "$INSTALL_DIR/docker-compose.yml" up -d --build

log "Жду, пока приложение поднимется…"
up=0
for _ in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1; then up=1; break; fi
  sleep 1
done

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
[ -n "$IP" ] || IP="localhost"

echo
if [ "$up" -eq 1 ]; then
  ok "Biblio запущен!"
else
  warn "Контейнер запущен, но /health пока не отвечает — проверьте логи: docker compose -f $INSTALL_DIR/docker-compose.yml logs -f"
fi
echo
echo "  Открыть:      http://${IP}:${PORT}"
echo "  Локально:     http://localhost:${PORT}"
echo "  Библиотека:   ${LIBRARY_DIR}"
echo "  Установка:    ${INSTALL_DIR}"
echo
echo "  Полезные команды:"
echo "    docker compose -f ${INSTALL_DIR}/docker-compose.yml logs -f    # логи"
echo "    docker compose -f ${INSTALL_DIR}/docker-compose.yml restart    # перезапуск"
echo "    docker compose -f ${INSTALL_DIR}/docker-compose.yml down       # остановить"
echo "    sudo ./install.sh --library ${LIBRARY_DIR}                     # обновить и перезапустить"
echo