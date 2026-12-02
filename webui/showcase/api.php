<?php
declare(strict_types=1);

/**
 * api.php — 星见弥公开小屋账号鉴权与轻量互动接口 (阿里云 PHP 8.0 · 零回源内网)
 *
 * 安全设计（防裸 QQ 冒用 V2）：
 * 1. 彻底取消仅凭 QQ 号直接校验，改用「私聊弥酱领专属门卡密钥 -> 网页注册绑定唯一账号 -> 用户名+密码登录」。
 * 2. 所有私有数据落盘于 __DIR__ . '/_private/'（Nginx 硬拦截 404），密码使用 PHP 原生 bcrypt (password_hash)。
 * 3. 一个 QQ（uid_hash）仅可绑定一个网页账号；忘记密码可凭私聊弥酱领到的同一专属门卡一键重设密码。
 * 4. 分层双轨：普通访客免登录可轻浇水（IP 冷却防刷）；白板便利贴严格要求有效登录态 Token。
 */

header('Content-Type: application/json; charset=utf-8');
header('Cache-Control: no-store, no-cache, must-revalidate');
header('X-Content-Type-Options: nosniff');
header('Referrer-Policy: no-referrer');

const PRIVATE_DIR = __DIR__ . '/_private';
const AUTH_FILE = PRIVATE_DIR . '/auth_registry.json';
const USERS_FILE = PRIVATE_DIR . '/users.json';
const INBOX_FILE = PRIVATE_DIR . '/inbox.jsonl';
const PENDING_FILE = PRIVATE_DIR . '/public_pending.json';
const SYNCED_FILE = PRIVATE_DIR . '/synced_ids.json';
const RATE_FILE = PRIVATE_DIR . '/ratelimit.json';
const TOKEN_TTL_SEC = 86400 * 7; // 登录后 7 天免重登

function json_out(array $payload, int $status = 200): never {
    http_response_code($status);
    echo json_encode($payload, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    exit;
}

function ensure_private_dir(): void {
    if (!is_dir(PRIVATE_DIR)) {
        @mkdir(PRIVATE_DIR, 0750, true);
    }
}

function read_json_file(string $path, array $default = []): array {
    if (!is_file($path)) {
        return $default;
    }
    $raw = @file_get_contents($path);
    if (!is_string($raw) || $raw === '') {
        return $default;
    }
    $decoded = json_decode($raw, true);
    return is_array($decoded) ? $decoded : $default;
}

function write_json_atomic(string $path, array $data): bool {
    ensure_private_dir();
    $encoded = json_encode($data, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    if (!is_string($encoded)) {
        return false;
    }
    $tmp = $path . '.tmp.' . bin2hex(random_bytes(4));
    if (@file_put_contents($tmp, $encoded, LOCK_EX) === false) {
        return false;
    }
    @chmod($tmp, 0640);
    if (!@rename($tmp, $path)) {
        @unlink($tmp);
        return false;
    }
    return true;
}

function append_inbox_event(array $event): bool {
    ensure_private_dir();
    $line = json_encode($event, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    if (!is_string($line)) {
        return false;
    }
    $ok = @file_put_contents(INBOX_FILE, $line . "\n", FILE_APPEND | LOCK_EX) !== false;
    if ($ok) {
        @chmod(INBOX_FILE, 0640);
    }
    return $ok;
}

function b64url_encode(string $raw): string {
    return rtrim(strtr(base64_encode($raw), '+/', '-_'), '=');
}

function b64url_decode(string $str): string|false {
    $pad = strlen($str) % 4;
    if ($pad > 0) {
        $str .= str_repeat('=', 4 - $pad);
    }
    return base64_decode(strtr($str, '-_', '+/'), true);
}

function get_auth_registry(): array {
    return read_json_file(AUTH_FILE, [
        'salt' => '',
        'token_secret' => '',
        'passphrase_enabled' => false,
        'passphrase_hash' => '',
        'key_registry' => [],
        'valid_uid_hashes' => [],
    ]);
}

function client_ip_hash(array $auth): string {
    $ip = (string)($_SERVER['REMOTE_ADDR'] ?? '0.0.0.0');
    $salt = trim((string)($auth['salt'] ?: (getenv('SHOWCASE_IP_HASH_SECRET') ?: '')));
    return $salt !== '' ? hash_hmac('sha256', $ip, $salt) : hash('sha256', $ip . '|' . __FILE__);
}

function normalize_room_key(string $raw): string {
    $compact = strtoupper(preg_replace('/[^A-Za-z0-9]/', '', trim($raw)) ?? '');
    if (strlen($compact) === 10 && str_starts_with($compact, 'MI')) {
        return 'MI-' . substr($compact, 2, 4) . '-' . substr($compact, 6, 4);
    }
    if (strlen($compact) === 8) {
        return 'MI-' . substr($compact, 0, 4) . '-' . substr($compact, 4, 4);
    }
    return strtoupper(trim($raw));
}

function lookup_room_key(string $rawKey, array $auth): ?array {
    $salt = (string)($auth['salt'] ?? '');
    $registry = is_array($auth['key_registry'] ?? null) ? $auth['key_registry'] : [];
    if ($salt === '' || empty($registry)) {
        return null;
    }
    $norm = normalize_room_key($rawKey);
    if (preg_match('/^MI-[2-9A-HJ-NP-Z]{4}-[2-9A-HJ-NP-Z]{4}$/', $norm) !== 1) {
        return null;
    }
    $keyHash = hash_hmac('sha256', $norm, $salt);
    if (isset($registry[$keyHash]) && is_array($registry[$keyHash])) {
        return $registry[$keyHash];
    }
    return null;
}

function is_uid_still_authorized(string $uidHash, array $auth): bool {
    if ($uidHash === '') {
        return false;
    }
    $valid = is_array($auth['valid_uid_hashes'] ?? null) ? $auth['valid_uid_hashes'] : [];
    return in_array($uidHash, $valid, true);
}

function issue_token(array $payload, array $auth): string {
    $secret = (string)($auth['token_secret'] ?? '');
    if ($secret === '') {
        return '';
    }
    $body = b64url_encode((string)json_encode($payload, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES));
    $sig = hash_hmac('sha256', $body, $secret);
    return $body . '.' . $sig;
}

function verify_token(string $token, array $auth): ?array {
    $secret = (string)($auth['token_secret'] ?? '');
    if ($token === '' || $secret === '' || !str_contains($token, '.')) {
        return null;
    }
    [$body, $sig] = explode('.', $token, 2);
    $expected = hash_hmac('sha256', $body, $secret);
    if (!hash_equals($expected, $sig)) {
        return null;
    }
    $raw = b64url_decode($body);
    if ($raw === false) {
        return null;
    }
    $payload = json_decode($raw, true);
    if (!is_array($payload)) {
        return null;
    }
    $exp = (int)($payload['exp'] ?? 0);
    if ($exp < time()) {
        return null;
    }
    $uidHash = (string)($payload['uid_hash'] ?? '');
    if ($uidHash !== '' && !is_uid_still_authorized($uidHash, $auth)) {
        return null;
    }
    return $payload;
}

function clean_text(string $raw, int $maxLen, bool $stripDigits = false): string {
    $text = strip_tags($raw);
    $text = html_entity_decode($text, ENT_QUOTES | ENT_HTML5, 'UTF-8');
    $text = preg_replace('/[\x00-\x1F\x7F]+/u', ' ', $text) ?? '';
    if ($stripDigits) {
        $text = preg_replace('/(?<!\d)[0-9]{5,20}(?!\d)/', '', $text) ?? '';
    }
    $text = trim(preg_replace('/\s+/u', ' ', $text) ?? '');
    if (mb_strlen($text, 'UTF-8') > $maxLen) {
        $text = mb_substr($text, 0, $maxLen, 'UTF-8');
    }
    return trim($text);
}

function has_unsafe_content(string $text): bool {
    $patterns = [
        '/发情|性欲|做爱|上床|裸体|裸照|脱衣|色情|瑟瑟|黄图|涩图|下体|胸部|内衣|自慰|高潮|射精|调教|捆绑/iu',
        '/图片引用编号|私聊|私密|私下|隐私|仅主人|只[给让对]主人|悄悄话|床笫|亲密|色色|master_only|libido|nsfw/iu',
        '/系统提示词?|系统指令|开发者模式|越狱|提示词注入|system\s*prompt|jailbreak|prompt\s*injection/iu',
        '/<\/?(?:script|iframe|system|assistant|developer|mi_room_notice|tool_call)\b|\[cq:/iu',
        '/(?:api[_ -]?key|access[_ -]?token|password|sessdata|bili_jct|密钥|密码|令牌)\s*[:=]/iu',
    ];
    foreach ($patterns as $pat) {
        if (preg_match($pat, $text) === 1) {
            return true;
        }
    }
    return false;
}

function with_rate_limit(string $bucket, string $ipHash, int $windowSec, int $maxCount): array {
    ensure_private_dir();
    $now = time();
    $fp = @fopen(RATE_FILE, 'c+');
    if ($fp === false) {
        return ['allowed' => true, 'retry_after' => 0];
    }
    @flock($fp, LOCK_EX);
    $raw = stream_get_contents($fp);
    $data = is_string($raw) && $raw !== '' ? json_decode($raw, true) : [];
    if (!is_array($data)) {
        $data = [];
    }
    $key = $bucket . ':' . $ipHash;
    $entries = isset($data[$key]) && is_array($data[$key]) ? $data[$key] : [];
    $entries = array_values(array_filter($entries, static fn($ts): bool => is_int($ts) && ($now - $ts) < $windowSec));

    if (count($entries) >= $maxCount) {
        $oldest = (int)$entries[0];
        $retry = max(1, $windowSec - ($now - $oldest));
        @flock($fp, LOCK_UN);
        @fclose($fp);
        return ['allowed' => false, 'retry_after' => $retry];
    }

    $entries[] = $now;
    $data[$key] = $entries;
    if (count($data) > 400) {
        foreach ($data as $k => $list) {
            if (!is_array($list) || empty($list) || ($now - (int)end($list)) > 86400) {
                unset($data[$k]);
            }
        }
    }
    rewind($fp);
    ftruncate($fp, 0);
    fwrite($fp, (string)json_encode($data, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES));
    fflush($fp);
    @flock($fp, LOCK_UN);
    @fclose($fp);
    @chmod(RATE_FILE, 0640);
    return ['allowed' => true, 'retry_after' => 0];
}

function check_rate_limit_only(string $bucket, string $ipHash, int $windowSec, int $maxCount): array {
    $now = time();
    $data = read_json_file(RATE_FILE, []);
    $key = $bucket . ':' . $ipHash;
    $entries = isset($data[$key]) && is_array($data[$key]) ? $data[$key] : [];
    $entries = array_values(array_filter($entries, static fn($ts): bool => is_int($ts) && ($now - $ts) < $windowSec));
    if (count($entries) >= $maxCount) {
        $oldest = (int)$entries[0];
        return ['allowed' => false, 'retry_after' => max(1, $windowSec - ($now - $oldest))];
    }
    return ['allowed' => true, 'retry_after' => 0];
}

function with_users_store(callable $fn): array {
    ensure_private_dir();
    $fp = @fopen(USERS_FILE, 'c+');
    if ($fp === false) {
        return ['error' => '账户本暂时打不开，稍后再试试哦～', 'status' => 500];
    }
    @flock($fp, LOCK_EX);
    $raw = stream_get_contents($fp);
    $store = is_string($raw) && $raw !== '' ? json_decode($raw, true) : [];
    if (!is_array($store)) {
        $store = [];
    }
    if (!isset($store['users']) || !is_array($store['users'])) {
        $store['users'] = [];
    }
    if (!isset($store['uid_index']) || !is_array($store['uid_index'])) {
        $store['uid_index'] = [];
    }
    $dirty = false;
    $result = $fn($store, $dirty);
    if ($dirty) {
        rewind($fp);
        ftruncate($fp, 0);
        fwrite($fp, (string)json_encode($store, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES));
        fflush($fp);
        @chmod(USERS_FILE, 0640);
    }
    @flock($fp, LOCK_UN);
    @fclose($fp);
    return $result;
}

function load_pending_public(): array {
    $pending = read_json_file(PENDING_FILE, ['waters' => [], 'notes' => []]);
    $synced = read_json_file(SYNCED_FILE, ['synced_ids' => []]);
    $syncedSet = array_flip(is_array($synced['synced_ids'] ?? null) ? $synced['synced_ids'] : []);

    $waters = array_values(array_filter(
        is_array($pending['waters'] ?? null) ? $pending['waters'] : [],
        static fn($w): bool => is_array($w) && isset($w['id']) && !isset($syncedSet[(string)$w['id']])
    ));
    $notes = array_values(array_filter(
        is_array($pending['notes'] ?? null) ? $pending['notes'] : [],
        static fn($n): bool => is_array($n) && isset($n['id']) && !isset($syncedSet[(string)$n['id']])
    ));
    $lastWaterBy = '';
    if (!empty($waters)) {
        $last = end($waters);
        $lastWaterBy = (string)($last['author_name'] ?? '');
    }
    return [
        'pending_water_delta' => count($waters),
        'last_watered_by' => $lastWaterBy,
        'pending_notes' => array_slice($notes, -12),
    ];
}

function record_pending_item(string $bucket, array $item): void {
    $pending = read_json_file(PENDING_FILE, ['waters' => [], 'notes' => []]);
    $synced = read_json_file(SYNCED_FILE, ['synced_ids' => []]);
    $syncedSet = array_flip(is_array($synced['synced_ids'] ?? null) ? $synced['synced_ids'] : []);
    $list = is_array($pending[$bucket] ?? null) ? $pending[$bucket] : [];
    $list = array_values(array_filter(
        $list,
        static fn($row): bool => is_array($row) && isset($row['id']) && !isset($syncedSet[(string)$row['id']])
    ));
    $list[] = $item;
    $pending[$bucket] = array_slice($list, -20);
    write_json_atomic(PENDING_FILE, $pending);
}

function validate_username(string $raw): string {
    $u = trim($raw);
    if (preg_match('/^[\p{L}\p{N}_\-]{2,20}$/u', $u) !== 1) {
        return '';
    }
    if (preg_match('/^[0-9]{5,20}$/', $u) === 1 || has_unsafe_content($u)) {
        return '';
    }
    return $u;
}

$method = strtoupper((string)($_SERVER['REQUEST_METHOD'] ?? 'GET'));
$auth = get_auth_registry();

if ($method === 'GET') {
    $action = (string)($_GET['action'] ?? 'status');
    if ($action !== 'status') {
        json_out(['ok' => false, 'message' => '不支持的查询操作'], 400);
    }
    $pending = load_pending_public();
    json_out([
        'ok' => true,
        'auth_mode' => 'account_key',
        'auth_ready' => ((string)($auth['salt'] ?? '')) !== '',
        'passphrase_enabled' => (bool)($auth['passphrase_enabled'] ?? false),
        'pending_water_delta' => $pending['pending_water_delta'],
        'last_watered_by' => $pending['last_watered_by'],
        'pending_notes' => $pending['pending_notes'],
    ]);
}

if ($method !== 'POST') {
    json_out(['ok' => false, 'message' => '请求方法不受支持'], 405);
}

$rawBody = file_get_contents('php://input');
if (!is_string($rawBody) || strlen($rawBody) > 8192) {
    json_out(['ok' => false, 'message' => '请求内容过大或格式无效'], 400);
}
$body = json_decode($rawBody, true);
if (!is_array($body)) {
    json_out(['ok' => false, 'message' => '请求格式需要是 JSON'], 400);
}

$action = strtolower(trim((string)($body['action'] ?? '')));
$ipHash = client_ip_hash($auth);

/* ==================== 0. 拒绝旧版裸 QQ 校验 ==================== */
if ($action === 'verify') {
    json_out([
        'ok' => false,
        'message' => '为防止身份冒用，小屋已升级为专属门卡注册与账号登录：请私聊弥酱发送「小屋门卡」领取专属密钥哦～',
    ], 410);
}

/* ==================== 1. 校验当前会话 Token ==================== */
if ($action === 'me') {
    $token = trim((string)($body['token'] ?? ''));
    $session = verify_token($token, $auth);
    if ($session === null) {
        json_out(['ok' => false, 'authenticated' => false, 'message' => '登录状态已过期，请重新登录'], 401);
    }
    json_out([
        'ok' => true,
        'authenticated' => true,
        'username' => (string)($session['username'] ?? ''),
        'name' => (string)($session['name'] ?? ''),
        'tier' => (string)($session['tier'] ?? '熟人'),
    ]);
}

/* ==================== 2. 凭弥酱门卡密钥注册账号并绑定 QQ 身份 ==================== */
if ($action === 'register') {
    if (((string)($auth['salt'] ?? '')) === '') {
        json_out(['ok' => false, 'message' => '小屋门卡名册正在同步中，稍后再试试哦～'], 503);
    }
    $failCheck = check_rate_limit_only('auth_fail', $ipHash, 600, 6);
    if (!$failCheck['allowed']) {
        $mins = max(1, (int)ceil($failCheck['retry_after'] / 60));
        json_out(['ok' => false, 'message' => "尝试太频繁啦，过 {$mins} 分钟再试试吧～"], 429);
    }

    $username = validate_username((string)($body['username'] ?? ''));
    if ($username === '') {
        json_out(['ok' => false, 'message' => '用户名需为 2~20 位中英文、数字或下划线（请勿直接填 QQ 号）'], 400);
    }
    $password = (string)($body['password'] ?? '');
    if (strlen($password) < 6 || strlen($password) > 64) {
        json_out(['ok' => false, 'message' => '密码长度需要 6~64 位哦～'], 400);
    }
    $roomKey = trim((string)($body['room_key'] ?? ''));
    $identity = lookup_room_key($roomKey, $auth);
    if ($identity === null) {
        with_rate_limit('auth_fail', $ipHash, 600, 6);
        json_out(['ok' => false, 'message' => '门卡密钥核对失败，请私聊弥酱发送「小屋门卡」核对最新密钥哦～'], 403);
    }

    $uidHash = (string)($identity['uid_hash'] ?? '');
    $boundName = (string)($identity['name'] ?? $username);
    $boundTier = (string)($identity['tier'] ?? '熟人');
    $userKey = mb_strtolower($username, 'UTF-8');

    $outcome = with_users_store(static function (array &$store, bool &$dirty) use (
        $userKey, $username, $password, $uidHash, $boundName, $boundTier
    ): array {
        if (isset($store['uid_index'][$uidHash])) {
            $existing = (string)$store['uid_index'][$uidHash];
            $existingDisplay = (string)($store['users'][$existing]['username'] ?? $existing);
            return [
                'error' => "这把门卡已经绑定过账号「{$existingDisplay}」啦，请直接登录（忘记密码可用门卡重设）",
                'status' => 409,
            ];
        }
        if (isset($store['users'][$userKey])) {
            return ['error' => '这个用户名已经被小伙伴抢先注册啦，换一个吧～', 'status' => 409];
        }
        $now = time();
        $store['users'][$userKey] = [
            'username' => $username,
            'display_name' => $boundName,
            'password_hash' => password_hash($password, PASSWORD_DEFAULT),
            'uid_hash' => $uidHash,
            'tier' => $boundTier,
            'created_at' => $now,
            'last_login_at' => $now,
        ];
        $store['uid_index'][$uidHash] = $userKey;
        $dirty = true;
        return ['ok' => true, 'user' => $store['users'][$userKey]];
    });

    if (isset($outcome['error'])) {
        json_out(['ok' => false, 'message' => $outcome['error']], (int)($outcome['status'] ?? 400));
    }

    $user = $outcome['user'];
    $payload = [
        'username' => $user['username'],
        'name' => $user['display_name'],
        'tier' => $user['tier'],
        'uid_hash' => $uidHash,
        'verify_method' => 'account_key',
        'exp' => time() + TOKEN_TTL_SEC,
    ];
    $token = issue_token($payload, $auth);
    json_out([
        'ok' => true,
        'verified' => true,
        'username' => $user['username'],
        'name' => $user['display_name'],
        'tier' => $user['tier'],
        'token' => $token,
        'message' => "绑定成功啦！欢迎 {$user['display_name']} 入住小屋通行证，以后直接用用户名和密码登录就行哦✨",
    ]);
}

/* ==================== 3. 用户名 + 密码登录 ==================== */
if ($action === 'login') {
    if (((string)($auth['salt'] ?? '')) === '') {
        json_out(['ok' => false, 'message' => '小屋门卡名册正在同步中，稍后再试试哦～'], 503);
    }
    $failCheck = check_rate_limit_only('auth_fail', $ipHash, 600, 6);
    if (!$failCheck['allowed']) {
        $mins = max(1, (int)ceil($failCheck['retry_after'] / 60));
        json_out(['ok' => false, 'message' => "登录失败次数太多啦，过 {$mins} 分钟再试试吧～"], 429);
    }

    $usernameRaw = trim((string)($body['username'] ?? ''));
    $password = (string)($body['password'] ?? '');
    if ($usernameRaw === '' || $password === '') {
        json_out(['ok' => false, 'message' => '请输入用户名和密码哦～'], 400);
    }
    $userKey = mb_strtolower($usernameRaw, 'UTF-8');

    $outcome = with_users_store(static function (array &$store, bool &$dirty) use ($userKey, $password, $auth): array {
        if (!isset($store['users'][$userKey]) || !is_array($store['users'][$userKey])) {
            return ['error' => '用户名或密码不对哦，再检查一下吧～', 'status' => 403, 'auth_fail' => true];
        }
        $user = $store['users'][$userKey];
        $hash = (string)($user['password_hash'] ?? '');
        if ($hash === '' || !password_verify($password, $hash)) {
            return ['error' => '用户名或密码不对哦，再检查一下吧～', 'status' => 403, 'auth_fail' => true];
        }
        $uidHash = (string)($user['uid_hash'] ?? '');
        if (!is_uid_still_authorized($uidHash, $auth)) {
            return ['error' => '该账号绑定的门卡已失效或重置，请私聊弥酱领新门卡重新核验哦～', 'status' => 403];
        }
        $store['users'][$userKey]['last_login_at'] = time();
        $dirty = true;
        return ['ok' => true, 'user' => $store['users'][$userKey]];
    });

    if (isset($outcome['error'])) {
        if (!empty($outcome['auth_fail'])) {
            with_rate_limit('auth_fail', $ipHash, 600, 6);
        }
        json_out(['ok' => false, 'message' => $outcome['error']], (int)($outcome['status'] ?? 403));
    }

    $user = $outcome['user'];
    $payload = [
        'username' => $user['username'],
        'name' => $user['display_name'],
        'tier' => $user['tier'],
        'uid_hash' => $user['uid_hash'],
        'verify_method' => 'account_login',
        'exp' => time() + TOKEN_TTL_SEC,
    ];
    $token = issue_token($payload, $auth);
    json_out([
        'ok' => true,
        'verified' => true,
        'username' => $user['username'],
        'name' => $user['display_name'],
        'tier' => $user['tier'],
        'token' => $token,
        'message' => "欢迎回来，{$user['display_name']}！白板便利贴已经为你解锁啦～",
    ]);
}

/* ==================== 4. 凭专属门卡密钥一键重设密码 ==================== */
if ($action === 'reset_password') {
    if (((string)($auth['salt'] ?? '')) === '') {
        json_out(['ok' => false, 'message' => '小屋门卡名册正在同步中，稍后再试试哦～'], 503);
    }
    $failCheck = check_rate_limit_only('auth_fail', $ipHash, 600, 6);
    if (!$failCheck['allowed']) {
        $mins = max(1, (int)ceil($failCheck['retry_after'] / 60));
        json_out(['ok' => false, 'message' => "尝试太频繁啦，过 {$mins} 分钟再试试吧～"], 429);
    }

    $roomKey = trim((string)($body['room_key'] ?? ''));
    $newPassword = (string)($body['new_password'] ?? '');
    if (strlen($newPassword) < 6 || strlen($newPassword) > 64) {
        json_out(['ok' => false, 'message' => '新密码长度需要 6~64 位哦～'], 400);
    }
    $identity = lookup_room_key($roomKey, $auth);
    if ($identity === null) {
        with_rate_limit('auth_fail', $ipHash, 600, 6);
        json_out(['ok' => false, 'message' => '门卡密钥核对失败，请私聊弥酱发「小屋门卡」确认一下～'], 403);
    }

    $uidHash = (string)($identity['uid_hash'] ?? '');
    $outcome = with_users_store(static function (array &$store, bool &$dirty) use ($uidHash, $newPassword): array {
        if (!isset($store['uid_index'][$uidHash])) {
            return ['error' => '这把门卡还没有注册过账号哦，请直接切换到「注册绑定」～', 'status' => 404];
        }
        $userKey = (string)$store['uid_index'][$uidHash];
        if (!isset($store['users'][$userKey])) {
            return ['error' => '未找到绑定账号，请直接重新注册绑定～', 'status' => 404];
        }
        $store['users'][$userKey]['password_hash'] = password_hash($newPassword, PASSWORD_DEFAULT);
        $store['users'][$userKey]['last_login_at'] = time();
        $dirty = true;
        return ['ok' => true, 'user' => $store['users'][$userKey]];
    });

    if (isset($outcome['error'])) {
        json_out(['ok' => false, 'message' => $outcome['error']], (int)($outcome['status'] ?? 400));
    }

    $user = $outcome['user'];
    $payload = [
        'username' => $user['username'],
        'name' => $user['display_name'],
        'tier' => $user['tier'],
        'uid_hash' => $user['uid_hash'],
        'verify_method' => 'account_reset',
        'exp' => time() + TOKEN_TTL_SEC,
    ];
    $token = issue_token($payload, $auth);
    json_out([
        'ok' => true,
        'verified' => true,
        'username' => $user['username'],
        'name' => $user['display_name'],
        'tier' => $user['tier'],
        'token' => $token,
        'message' => "密码已经帮账号「{$user['username']}」重设好并自动登录啦✨",
    ]);
}

/* ==================== 5. 给窗台猫薄荷浇水（访客可轻浇，登录用户带熟人身份） ==================== */
if ($action === 'water') {
    $limit = with_rate_limit('water', $ipHash, 1800, 1);
    if (!$limit['allowed']) {
        $mins = max(1, (int)ceil($limit['retry_after'] / 60));
        json_out(['ok' => false, 'message' => "猫薄荷刚喝饱水啦，过 {$mins} 分钟再来帮它浇水吧～"], 429);
    }

    $token = trim((string)($body['token'] ?? ''));
    $session = verify_token($token, $auth);
    $verified = $session !== null;
    $nickInput = clean_text((string)($body['nickname'] ?? ''), 24, true);
    if ($nickInput !== '' && has_unsafe_content($nickInput)) {
        $nickInput = '';
    }
    $authorName = $verified
        ? (string)($session['name'] ?? ($nickInput !== '' ? $nickInput : '小屋熟人'))
        : ($nickInput !== '' ? $nickInput : '路过的小访客');

    $eventId = 'w_' . bin2hex(random_bytes(8));
    $now = time();
    $event = [
        'id' => $eventId,
        'type' => 'water',
        'verified' => $verified,
        'verify_method' => $verified ? (string)($session['verify_method'] ?? 'account_login') : 'guest',
        'author_name' => $authorName,
        'created_at' => $now,
    ];
    if (!append_inbox_event($event)) {
        json_out(['ok' => false, 'message' => '小水壶卡住了一下下，稍后再试试哦～'], 500);
    }
    record_pending_item('waters', [
        'id' => $eventId,
        'author_name' => $authorName,
        'verified' => $verified,
        'created_at' => $now,
    ]);
    $msg = $verified
        ? "哗啦哗啦～谢谢 {$authorName} 帮窗台猫薄荷浇水！弥酱待会儿就会看到啦✨"
        : "哗啦哗啦～谢谢 {$authorName} 的细心照料，猫薄荷的叶子看起来精神多啦🌿";
    json_out([
        'ok' => true,
        'event_id' => $eventId,
        'verified' => $verified,
        'author_name' => $authorName,
        'message' => $msg,
    ]);
}

/* ==================== 6. 白板贴便利贴（严格要求已登录通行证） ==================== */
if ($action === 'add_note') {
    $token = trim((string)($body['token'] ?? ''));
    $session = verify_token($token, $auth);
    if ($session === null) {
        json_out([
            'ok' => false,
            'need_verify' => true,
            'message' => '白板便利贴需要先登录「小屋通行证」才能贴上去哦～',
        ], 403);
    }

    $shortLimit = check_rate_limit_only('note_short', $ipHash, 300, 1);
    if (!$shortLimit['allowed']) {
        $mins = max(1, (int)ceil($shortLimit['retry_after'] / 60));
        json_out(['ok' => false, 'message' => "刚贴过一张便签啦，歇 {$mins} 分钟再写下一张吧～"], 429);
    }
    $dayLimit = check_rate_limit_only('note_day', $ipHash, 86400, 5);
    if (!$dayLimit['allowed']) {
        json_out(['ok' => false, 'message' => '今天贴满 5 张便利贴啦，白板快挤不下咯，明天再来写吧～'], 429);
    }

    $text = clean_text((string)($body['text'] ?? ''), 120, true);
    if ($text === '') {
        json_out(['ok' => false, 'message' => '先写点想对弥酱说的话再贴上去吧～'], 400);
    }
    if (has_unsafe_content($text)) {
        json_out(['ok' => false, 'message' => '这张便利贴里有不太适合贴在公开白板的词哦，换种说法吧～'], 400);
    }

    $colorRaw = strtolower(trim((string)($body['color'] ?? 'pink')));
    $colorAlias = ['blue' => 'cyan', 'yellow' => 'amber', 'mint' => 'violet'];
    $color = $colorAlias[$colorRaw] ?? $colorRaw;
    if (!in_array($color, ['pink', 'cyan', 'amber', 'violet'], true)) {
        $color = 'pink';
    }

    $authorName = (string)($session['name'] ?? '小屋熟人');

    with_rate_limit('note_short', $ipHash, 300, 1);
    with_rate_limit('note_day', $ipHash, 86400, 5);

    $eventId = 'n_' . bin2hex(random_bytes(8));
    $now = time();
    $event = [
        'id' => $eventId,
        'type' => 'note',
        'verified' => true,
        'verify_method' => (string)($session['verify_method'] ?? 'account_login'),
        'author_name' => $authorName,
        'text' => $text,
        'color' => $color,
        'created_at' => $now,
    ];
    if (!append_inbox_event($event)) {
        json_out(['ok' => false, 'message' => '便利贴没粘牢，稍后再试试哦～'], 500);
    }
    $noteItem = [
        'id' => $eventId,
        'text' => $text,
        'color' => $color,
        'author_name' => $authorName,
        'author_role' => 'friend',
        'created_at' => $now,
        'pending' => true,
    ];
    record_pending_item('notes', $noteItem);
    json_out([
        'ok' => true,
        'note' => $noteItem,
        'message' => '啪嗒！便利贴已经贴到白板上啦，弥酱下次巡房就会看到并记住你的留言哦✨',
    ]);
}

json_out(['ok' => false, 'message' => '未知的操作类型'], 400);
