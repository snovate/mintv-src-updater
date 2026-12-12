package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import okhttp3.*;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.TimeUnit;
import java.util.regex.*;

/** Bounded data-only rules. No script, reflection, or downloaded code execution. */
final class LiveRuleProvider implements RoomProvider {
    interface Transport { JsonElement request(String url, String method, String body, Map<String,String> headers) throws IOException; }
    private static final OkHttpClient HTTP = new OkHttpClient.Builder()
            .dns(host -> {
                List<InetAddress> addresses = okhttp3.Dns.SYSTEM.lookup(host);
                for (InetAddress address : addresses)
                    if (address.isAnyLocalAddress() || address.isLoopbackAddress() || address.isLinkLocalAddress()
                            || address.isSiteLocalAddress() || address.isMulticastAddress())
                        throw new UnknownHostException("NON_PUBLIC_ADDRESS");
                return addresses;
            }).followRedirects(false).followSslRedirects(false)
            .connectTimeout(5, TimeUnit.SECONDS).readTimeout(8, TimeUnit.SECONDS)
            .callTimeout(12, TimeUnit.SECONDS).build();
    private static final Pattern VARIABLE = Pattern.compile("\\$\\{([a-zA-Z][a-zA-Z0-9_]*)\\}");
    private final String id, name;
    private final JsonObject rule;
    private final Set<String> hosts;
    private final Transport transport;
    private final Map<String,Map<Integer,String>> tokens = new HashMap<>();
    private final Map<String,Set<String>> roomHistory = new HashMap<>();
    private final Map<String,Integer> completed = new HashMap<>();

    LiveRuleProvider(String id, String name, JsonObject rule) {
        this(id, name, rule, LiveRuleProvider::request);
    }
    LiveRuleProvider(String id, String name, JsonObject rule, Transport transport) {
        validate(rule);
        this.id = id; this.name = name; this.rule = rule.deepCopy(); this.transport = transport;
        Set<String> allowed = new HashSet<>();
        rule.getAsJsonArray("hosts").forEach(value -> allowed.add(value.getAsString()));
        hosts = Set.copyOf(allowed);
    }
    public String id() { return id; }
    public String name() { return name; }
    public Availability availability() {
        return rule.has("rooms") ? Availability.DIRECTORY : Availability.ROOM_ONLY;
    }
    public String limitation() { return rule.has("play") ? "" : "PLAY_UNSUPPORTED"; }
    LiveRuleProvider sessionCopy() { return new LiveRuleProvider(id, name, rule, transport); }
    static void validate(JsonObject rule) {
        for (String key : rule.keySet())
            if (!Set.of("hosts", "categories", "rooms", "play").contains(key))
                throw new IllegalArgumentException("UNKNOWN_RULE_OPTION");
        if (!rule.has("hosts") || !rule.get("hosts").isJsonArray()
                || rule.getAsJsonArray("hosts").isEmpty() || rule.getAsJsonArray("hosts").size() > 32)
            throw new IllegalArgumentException("INVALID_RULE_HOSTS");
        Set<String> allowed = new HashSet<>();
        for (JsonElement item : rule.getAsJsonArray("hosts")) {
            String host = item.getAsString();
            if (!host.matches("[a-z0-9][a-z0-9.-]*") || host.equals("localhost")
                    || host.endsWith(".local") || host.endsWith(".internal") || host.endsWith(".lan")
                    || host.matches("[0-9.]+")) throw new IllegalArgumentException("INVALID_RULE_HOST");
            allowed.add(host);
        }
        if (!rule.has("rooms") && !rule.has("play")) throw new IllegalArgumentException("EMPTY_RULE");
        for (String operation : List.of("categories", "rooms", "play")) {
            if (!rule.has(operation)) continue;
            JsonObject spec = rule.getAsJsonObject(operation);
            if (!spec.has("list") || !spec.has("fields")) throw new IllegalArgumentException("INVALID_OPERATION");
            for (String key : spec.keySet()) if (!Set.of("steps", "list", "fields", "pagination", "streamHeaders",
                    "headerFields", "errorPath", "singleton").contains(key)) throw new IllegalArgumentException("UNKNOWN_OPERATION_OPTION");
            Set<String> required = switch (operation) {
                case "categories" -> Set.of("id", "name");
                case "rooms" -> Set.of("id", "title");
                default -> Set.of("url");
            };
            if (!spec.getAsJsonObject("fields").keySet().containsAll(required))
                throw new IllegalArgumentException("MISSING_IDENTITY_FIELDS");
            validatePath(spec.get("list").getAsString());
            for (var field : spec.getAsJsonObject("fields").entrySet()) {
                JsonElement value = field.getValue();
                if (value.isJsonPrimitive()) validatePath(value.getAsString());
                else {
                    JsonObject config = value.getAsJsonObject();
                    if (!Set.of("path", "paths", "default", "values", "transform").containsAll(config.keySet()))
                        throw new IllegalArgumentException("UNKNOWN_FIELD_OPTION");
                    if (config.has("path")) validatePath(config.get("path").getAsString());
                    if (config.has("paths")) for (JsonElement path : config.getAsJsonArray("paths")) validatePath(path.getAsString());
                    if (config.has("transform") && !Set.of("text", "url", "lower", "boolean", "seconds").contains(
                            config.get("transform").getAsString())) throw new IllegalArgumentException("UNKNOWN_TRANSFORM");
                }
            }
            JsonArray steps = spec.getAsJsonArray("steps");
            if (steps == null || steps.isEmpty() || steps.size() > 4) throw new IllegalArgumentException("INVALID_STEPS");
            for (JsonElement item : steps) {
                JsonObject step = item.getAsJsonObject();
                for (String key : step.keySet()) if (!Set.of("url", "method", "headers", "form", "json", "checks", "extract").contains(key))
                    throw new IllegalArgumentException("UNKNOWN_STEP_OPTION");
                if (step.has("headers")) for (String header : step.getAsJsonObject("headers").keySet())
                    if (Set.of("host", "connection", "content-length").contains(header.toLowerCase(Locale.ROOT)))
                        throw new IllegalArgumentException("UNSAFE_HEADER");
                String method = string(step, "method", "GET");
                if (!Set.of("GET", "POST").contains(method)) throw new IllegalArgumentException("INVALID_METHOD");
                if (step.has("json") && step.has("form")) throw new IllegalArgumentException("CONFLICTING_BODY");
                if ((step.has("json") || step.has("form")) && !method.equals("POST"))
                    throw new IllegalArgumentException("BODY_REQUIRES_POST");
                String url = step.get("url").getAsString();
                if (url.length() > 8192 || url.substring(0, url.indexOf('/', 8) < 0 ? url.length() : url.indexOf('/', 8)).contains("${"))
                    throw new IllegalArgumentException("DYNAMIC_HOST_FORBIDDEN");
                checkUrl(VARIABLE.matcher(url).replaceAll("value"), allowed);
                if (step.has("checks")) for (var check : step.getAsJsonObject("checks").entrySet())
                    validatePath(check.getKey());
                if (step.has("extract")) for (var value : step.getAsJsonObject("extract").entrySet()) {
                    if (!value.getKey().matches("[a-zA-Z][a-zA-Z0-9_]*")
                            || Set.of("category", "room", "page", "offset", "cursor").contains(value.getKey()))
                        throw new IllegalArgumentException("RESERVED_VARIABLE");
                    validatePath(value.getValue().getAsString());
                }
            }
            if (spec.has("pagination")) {
                JsonObject paging = spec.getAsJsonObject("pagination");
                if (!Set.of("mode", "size", "next", "more").containsAll(paging.keySet()))
                    throw new IllegalArgumentException("UNKNOWN_PAGINATION_OPTION");
                if (!Set.of("page", "offset", "cursor", "none").contains(string(paging, "mode", "none")))
                    throw new IllegalArgumentException("INVALID_PAGINATION");
                if (paging.has("next")) validatePath(paging.get("next").getAsString());
                if (paging.has("more")) validatePath(paging.get("more").getAsString());
                int size = paging.has("size") ? paging.get("size").getAsInt() : 20;
                if (size < 1 || size > 500) throw new IllegalArgumentException("INVALID_PAGE_SIZE");
            }
            if (spec.has("errorPath")) validatePath(spec.get("errorPath").getAsString());
            if (spec.has("headerFields")) for (var header : spec.getAsJsonObject("headerFields").entrySet())
                validatePath(header.getValue().getAsString());
        }
    }
    private static void validatePath(String path) {
        if (!path.matches("(?:\\$|[a-zA-Z0-9_@-]+(?:\\.[a-zA-Z0-9_@-]+)*)"))
            throw new IllegalArgumentException("INVALID_FIELD_PATH");
    }
    static JsonElement path(JsonElement root, String path) {
        if ("$".equals(path)) return root;
        JsonElement value = root;
        for (String part : path.split("\\.")) {
            if (value == null || value.isJsonNull()) return JsonNull.INSTANCE;
            if (value.isJsonObject()) value = value.getAsJsonObject().get(part);
            else if (value.isJsonArray() && part.matches("\\d+")) {
                int index;
                try { index = Integer.parseInt(part); } catch (NumberFormatException error) { return JsonNull.INSTANCE; }
                value = index < value.getAsJsonArray().size() ? value.getAsJsonArray().get(index) : JsonNull.INSTANCE;
            } else return JsonNull.INSTANCE;
        }
        return value == null ? JsonNull.INSTANCE : value;
    }
    private static String scalar(JsonElement value) {
        return value != null && value.isJsonPrimitive() ? value.getAsString() : "";
    }
    private static String string(JsonObject value, String key, String fallback) {
        return value.has(key) ? value.get(key).getAsString() : fallback;
    }
    private static String replace(String template, Map<String,String> vars, boolean encode) throws IOException {
        Matcher matcher = VARIABLE.matcher(template);
        StringBuffer out = new StringBuffer();
        while (matcher.find()) {
            String value = vars.get(matcher.group(1));
            if (value == null) throw new IOException("MISSING_RULE_VARIABLE");
            if (encode) value = URLEncoder.encode(value, StandardCharsets.UTF_8).replace("+", "%20");
            matcher.appendReplacement(out, Matcher.quoteReplacement(value));
        }
        matcher.appendTail(out);
        if (out.length() > 32768) throw new IOException("RULE_VALUE_TOO_LARGE");
        return out.toString();
    }
    private record Response(JsonElement data, String url) {}
    private Response execute(JsonObject spec, Map<String,String> vars) throws IOException {
        JsonElement result = JsonNull.INSTANCE; String url = "";
        for (JsonElement item : spec.getAsJsonArray("steps")) {
            if (Thread.currentThread().isInterrupted()) throw new InterruptedIOException();
            JsonObject step = item.getAsJsonObject();
            url = replace(step.get("url").getAsString(), vars, true);
            checkUrl(url, hosts);
            Map<String,String> headers = new LinkedHashMap<>();
            if (step.has("headers")) for (var header : step.getAsJsonObject("headers").entrySet())
                headers.put(header.getKey(), replace(header.getValue().getAsString(), vars, false));
            String body = "";
            if (step.has("form")) {
                List<String> form = new ArrayList<>();
                for (var field : step.getAsJsonObject("form").entrySet())
                    form.add(URLEncoder.encode(field.getKey(), StandardCharsets.UTF_8) + "="
                            + URLEncoder.encode(replace(field.getValue().getAsString(), vars, false), StandardCharsets.UTF_8));
                body = String.join("&", form);
                headers.put("Content-Type", "application/x-www-form-urlencoded");
            } else if (step.has("json")) {
                JsonElement json = substitute(step.get("json"), vars);
                body = json.toString(); headers.put("Content-Type", "application/json");
            }
            result = transport.request(url, string(step, "method", "GET"), body, headers);
            if (step.has("checks")) for (var check : step.getAsJsonObject("checks").entrySet()) {
                if (!scalar(path(result, check.getKey())).equals(replace(check.getValue().getAsString(), vars, false)))
                    throw new IOException("UPSTREAM_IDENTITY_OR_STATUS_MISMATCH");
            }
            if (spec.has("errorPath") && truth(path(result, spec.get("errorPath").getAsString())))
                throw new IOException("UPSTREAM_REJECTED");
            if (step.has("extract")) for (var field : step.getAsJsonObject("extract").entrySet())
                vars.put(field.getKey(), scalar(path(result, field.getValue().getAsString())));
        }
        return new Response(result, url);
    }
    private static JsonElement substitute(JsonElement value, Map<String,String> vars) throws IOException {
        if (value.isJsonPrimitive() && value.getAsJsonPrimitive().isString())
            return new JsonPrimitive(replace(value.getAsString(), vars, false));
        if (value.isJsonObject()) {
            JsonObject next = new JsonObject();
            for (var item : value.getAsJsonObject().entrySet()) next.add(item.getKey(), substitute(item.getValue(), vars));
            return next;
        }
        if (value.isJsonArray()) {
            JsonArray next = new JsonArray();
            for (var item : value.getAsJsonArray()) next.add(substitute(item, vars));
            return next;
        }
        return value.deepCopy();
    }
    private static boolean truth(JsonElement value) {
        return Set.of("true", "1").contains(scalar(value).toLowerCase(Locale.ROOT));
    }
    private static JsonArray list(Response response, JsonObject spec) throws IOException {
        JsonElement value = path(response.data(), spec.get("list").getAsString());
        if (value.isJsonObject() && spec.has("singleton") && spec.get("singleton").getAsBoolean()) {
            JsonArray singleton = new JsonArray(); singleton.add(value); return singleton;
        }
        if (!value.isJsonArray()) throw new IOException("ROOM_SCHEMA_CHANGED");
        if (value.getAsJsonArray().size() > 5000) throw new IOException("TOO_MANY_RESULTS");
        return value.getAsJsonArray();
    }
    private String field(JsonElement item, JsonObject spec, String name, String base) throws IOException {
        JsonElement mapping = spec.getAsJsonObject("fields").get(name);
        if (mapping == null) return "";
        JsonObject options = mapping.isJsonObject() ? mapping.getAsJsonObject() : new JsonObject();
        String value = "";
        if (mapping.isJsonPrimitive()) value = scalar(path(item, mapping.getAsString()));
        else if (options.has("paths")) {
            for (var candidate : options.getAsJsonArray("paths")) {
                value = scalar(path(item, candidate.getAsString())); if (!value.isBlank()) break;
            }
        } else if (options.has("path")) value = scalar(path(item, options.get("path").getAsString()));
        if (value.isBlank()) value = string(options, "default", "");
        if (options.has("values")) value = string(options.getAsJsonObject("values"), value, value);
        if (value.length() > 16384) throw new IOException("FIELD_TOO_LARGE");
        switch (string(options, "transform", "text")) {
            case "lower" -> value = value.toLowerCase(Locale.ROOT);
            case "boolean" -> value = Boolean.toString(Set.of("true", "1").contains(value.toLowerCase(Locale.ROOT)));
            case "seconds" -> {
                try { value = Long.toString(Math.multiplyExact(Long.parseLong(value), 1000)); }
                catch (RuntimeException error) { throw new IOException("INVALID_EXPIRY"); }
            }
            case "url" -> {
                if (!value.isBlank()) {
                    HttpUrl resolved = Objects.requireNonNull(HttpUrl.parse(base)).resolve(value);
                    if (resolved == null || !Set.of("http", "https").contains(resolved.scheme()))
                        throw new IOException("INVALID_MEDIA_URL");
                    value = resolved.toString();
                }
            }
        }
        return value;
    }
    private static void identity(String id) throws IOException {
        if (id.isBlank() || id.length() > 256 || id.contains("/") || id.contains("$")
                || id.contains("?") || id.contains("#") || id.contains("\n"))
            throw new IOException("INVALID_ROOM_ID");
    }
    public List<Category> categories() throws Exception {
        if (!rule.has("categories")) return List.of();
        JsonObject spec = rule.getAsJsonObject("categories");
        Response response = execute(spec, new HashMap<>());
        Map<String,Category> result = new LinkedHashMap<>();
        for (JsonElement item : list(response, spec)) {
            String id = field(item, spec, "id", response.url()), name = field(item, spec, "name", response.url());
            if (id.isBlank() || name.isBlank()) throw new IOException("INVALID_CATEGORY");
            result.putIfAbsent(id, new Category(id, name, field(item, spec, "parent", response.url())));
        }
        return List.copyOf(result.values());
    }
    public synchronized Page rooms(String category, int page) throws Exception {
        if (!rule.has("rooms")) throw new IOException("DIRECTORY_UNSUPPORTED");
        if (page < 1 || page > 10000) throw new IOException("INVALID_PAGE");
        JsonObject spec = rule.getAsJsonObject("rooms");
        JsonObject paging = spec.has("pagination") ? spec.getAsJsonObject("pagination") : new JsonObject();
        String mode = string(paging, "mode", "none");
        if (page == 1) { tokens.remove(category); completed.remove(category); roomHistory.remove(category); }
        if (completed.containsKey(category) && page > completed.get(category)) return new Page(List.of(), false);
        Map<Integer,String> cursors = tokens.computeIfAbsent(category, ignored -> new HashMap<>());
        int size = paging.has("size") ? paging.get("size").getAsInt() : 20;
        if (size < 1 || size > 500) throw new IOException("INVALID_PAGE_SIZE");
        if (mode.equals("cursor") && page > 1 && !cursors.containsKey(page)) throw new IOException("MISSING_PAGE_CURSOR");
        Map<String,String> vars = new HashMap<>();
        vars.put("category", category); vars.put("page", Integer.toString(page));
        vars.put("offset", Long.toString((long)(page - 1) * size));
        vars.put("cursor", cursors.getOrDefault(page, ""));
        Response response = execute(spec, vars);
        JsonArray rows = list(response, spec);
        Map<String,Room> rooms = new LinkedHashMap<>();
        for (var item : rows) {
            String status = field(item, spec, "status", response.url());
            if (Set.of("offline", "ended").contains(status)) continue;
            String rid = field(item, spec, "id", response.url());
            identity(rid);
            String title = field(item, spec, "title", response.url());
            if (title.isBlank()) throw new IOException("INVALID_ROOM_TITLE");
            rooms.putIfAbsent(rid, new Room(id, rid, title, field(item, spec, "cover", response.url()),
                    field(item, spec, "owner", response.url()),
                    Set.of("true", "1").contains(field(item, spec, "adult", response.url())),
                    status.isBlank() ? "unknown" : status));
        }
        String cursor = paging.has("next") ? scalar(path(response.data(), paging.get("next").getAsString())) : "";
        boolean more = switch(mode) {
            case "none" -> false;
            case "cursor" -> !cursor.isBlank();
            default -> paging.has("more") ? truth(path(response.data(), paging.get("more").getAsString())) : rows.size() >= size;
        };
        Set<String> seen = roomHistory.computeIfAbsent(category, ignored -> new HashSet<>());
        if (!rooms.isEmpty() && seen.containsAll(rooms.keySet()) && more)
            throw new IOException("PAGINATION_NO_PROGRESS");
        if (seen.size() + rooms.size() > 100000) throw new IOException("ROOM_HISTORY_LIMIT");
        seen.addAll(rooms.keySet());
        if (mode.equals("cursor") && more) {
            if (cursor.equals(vars.get("cursor")) || cursors.containsValue(cursor)) throw new IOException("REPEATED_PAGE_CURSOR");
            if (cursors.size() >= 1000) throw new IOException("PAGE_LIMIT");
            cursors.put(page + 1, cursor);
        }
        if (!more) completed.put(category, page);
        return new Page(List.copyOf(rooms.values()), more);
    }
    public Play play(String room) throws Exception {
        if (!rule.has("play")) throw new IOException("PLAY_UNSUPPORTED");
        identity(room);
        JsonObject spec = rule.getAsJsonObject("play");
        Map<String,String> vars = new HashMap<>(Map.of("room", room));
        Response response = execute(spec, vars);
        List<Stream> streams = new ArrayList<>();
        for (var item : list(response, spec)) {
            String url = field(item, spec, "url", response.url());
            HttpUrl parsed = HttpUrl.parse(url);
            if (parsed == null || !Set.of("http", "https").contains(parsed.scheme())
                    || !parsed.username().isEmpty() || !parsed.password().isEmpty()) throw new IOException("INVALID_MEDIA_URL");
            Map<String,String> headers = new LinkedHashMap<>();
            if (spec.has("streamHeaders")) for (var header : spec.getAsJsonObject("streamHeaders").entrySet())
                headers.put(header.getKey(), replace(header.getValue().getAsString(), vars, false));
            if (spec.has("headerFields")) for (var header : spec.getAsJsonObject("headerFields").entrySet()) {
                String value = scalar(path(item, header.getValue().getAsString()));
                if (!value.isBlank()) headers.put(header.getKey(), value);
            }
            String expires = field(item, spec, "expiresAt", response.url());
            long expiry;
            try { expiry = expires.isBlank() ? 0 : Long.parseLong(expires); }
            catch (NumberFormatException error) { throw new IOException("INVALID_EXPIRY"); }
            if (expiry > 0 && expiry <= System.currentTimeMillis()) continue;
            String name = field(item, spec, "name", response.url());
            streams.add(new Stream(url, name.isBlank() ? "Live" : name, headers, field(item, spec, "type", response.url()), expiry));
        }
        if (streams.isEmpty()) throw new IOException("NO_PLAYABLE_STREAM");
        return new Play(streams, Map.of());
    }
    private static void checkUrl(String url, Set<String> hosts) {
        HttpUrl parsed = HttpUrl.parse(url);
        if (parsed == null || !parsed.isHttps() || !hosts.contains(parsed.host())
                || !parsed.username().isEmpty() || !parsed.password().isEmpty())
            throw new IllegalArgumentException("URL_OUTSIDE_RULE_HOSTS");
    }
    private static JsonElement request(String url, String method, String body, Map<String,String> headers) throws IOException {
        Request.Builder request = new Request.Builder().url(url).header("User-Agent", BroadcastHttp.UA);
        headers.forEach(request::header);
        if (method.equals("POST")) request.post(RequestBody.create(
                MediaType.parse(headers.getOrDefault("Content-Type", "application/json")), body));
        Call call = HTTP.newCall(request.build());
        com.github.catvod.utils.CallTimeout.trackCurrent(call);
        try (okhttp3.Response response = call.execute()) {
            if (!response.isSuccessful() || response.body() == null) throw new IOException("HTTP_" + response.code());
            try { return JsonParser.parseString(new String(BroadcastHttp.read(response.body().byteStream(), 2 * 1024 * 1024), StandardCharsets.UTF_8)); }
            catch (JsonParseException error) { throw new IOException("INVALID_JSON"); }
        }
    }
}
