#!/bin/sh
# Sao lưu / khôi phục PostgreSQL của FraudLens. Chạy trong dịch vụ `backup` (image postgres:16-alpine, cùng phiên bản
# với CSDL nên pg_dump/pg_restore khớp). Kết nối qua PGHOST/PGUSER/PGPASSWORD/PGDATABASE do docker-compose đặt.
#
#   sh /scripts/backup.sh loop                 # mặc định của dịch vụ: sao lưu ngay, rồi mỗi BACKUP_INTERVAL_S giây
#   sh /scripts/backup.sh now                  # sao lưu một lần
#   sh /scripts/backup.sh list                 # liệt kê bản sao lưu
#   sh /scripts/backup.sh restore <file> [--force]
#                                              # khôi phục từ /backups/<file>; ghi đè toàn bộ CSDL hiện tại
#
# Từ máy:  docker compose exec backup sh /scripts/backup.sh restore fraudlens-20261208T100000Z.dump
# Trước khi khôi phục phải dừng các dịch vụ dùng CSDL:  docker compose stop api worker monitor
# Sau khi khôi phục:  docker compose start api worker monitor
#                     docker compose exec api python -m fraudlens.tools.admin rebuild-redis
#                     docker compose exec api python -m fraudlens.tools.admin verify-audit
set -eu

DIR="${BACKUP_DIR:-/backups}"
KEEP="${BACKUP_KEEP:-24}"
INTERVAL="${BACKUP_INTERVAL_S:-3600}"

log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) backup: $*"; }

backup_now() {
    mkdir -p "$DIR"
    name="fraudlens-$(date -u +%Y%m%dT%H%M%SZ).dump"
    tmp="$DIR/.${name}.part"
    # -Fc: định dạng nén của pg_dump, khôi phục chọn lọc được. Ghi ra file tạm rồi đổi tên: bản dở dang
    # (mất điện, hết đĩa) không bao giờ mang tên .dump nên không bị coi là bản sao lưu hợp lệ.
    if ! pg_dump -Fc -f "$tmp"; then
        rm -f "$tmp"
        log "LỖI: pg_dump thất bại"
        return 1
    fi
    if ! pg_restore -l "$tmp" >/dev/null; then  # đọc lại mục lục: file hỏng thì bỏ
        rm -f "$tmp"
        log "LỖI: bản sao lưu không đọc lại được"
        return 1
    fi
    mv "$tmp" "$DIR/$name"
    log "đã ghi $name ($(du -h "$DIR/$name" | cut -f1))"
    # giữ KEEP bản mới nhất
    ls -1t "$DIR"/fraudlens-*.dump 2>/dev/null | tail -n +"$((KEEP + 1))" | while read -r old; do
        rm -f "$old"
        log "xóa bản cũ $(basename "$old")"
    done
}

restore() {
    file="$1"
    force="${2:-}"
    case "$file" in /*) ;; *) file="$DIR/$file" ;; esac
    [ -f "$file" ] || { log "LỖI: không có file $file"; exit 1; }
    pg_restore -l "$file" >/dev/null || { log "LỖI: $file không phải bản sao lưu hợp lệ"; exit 1; }
    # Không khôi phục khi dịch vụ khác còn kết nối: DROP TABLE sẽ chờ khóa hoặc ứng dụng ghi xen vào giữa chừng.
    others=$(psql -XAtqc "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()")
    if [ "$others" != "0" ] && [ "$force" != "--force" ]; then
        log "LỖI: còn $others kết nối khác tới CSDL. Dừng trước: docker compose stop api worker monitor (hoặc thêm --force)"
        exit 1
    fi
    log "khôi phục từ $(basename "$file") (ghi đè CSDL $PGDATABASE)..."
    # --clean --if-exists: xóa bảng hiện có rồi tạo lại; --single-transaction: lỗi giữa chừng thì không đổi gì.
    pg_restore --clean --if-exists --no-owner --single-transaction -d "$PGDATABASE" "$file"
    psql -XAtqc "SELECT 'giao dịch: ' || count(*) FROM transactions" \
         -c "SELECT 'hồ sơ: ' || count(*) FROM cases" \
         -c "SELECT 'audit: ' || count(*) FROM audit_log"
    log "xong. Tiếp theo: start api worker monitor, rebuild-redis, verify-audit"
}

case "${1:-loop}" in
    loop)
        log "chạy: mỗi ${INTERVAL}s, giữ $KEEP bản trong $DIR"
        until pg_isready -q; do sleep 2; done
        while true; do
            backup_now || true  # lỗi một lần không dừng vòng lặp; lần sau thử lại
            sleep "$INTERVAL"
        done
        ;;
    now) backup_now ;;
    list) ls -lht "$DIR"/fraudlens-*.dump 2>/dev/null || echo "chưa có bản sao lưu" ;;
    restore)
        [ $# -ge 2 ] || { echo "cách dùng: backup.sh restore <file> [--force]"; exit 2; }
        restore "$2" "${3:-}"
        ;;
    *) echo "lệnh: loop | now | list | restore <file> [--force]"; exit 2 ;;
esac
