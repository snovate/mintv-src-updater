package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import com.github.catvod.utils.CallTimeout;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.*;

/** Bounded adapter/API/media-byte evidence. Does not claim decoder or first-frame acceptance. */
public final class LiveHealthProbe {
    private static final String VERSION = "live-health-20261212";
    private static String adapter;
    private static final List<String> CHECKS = List.of("categories", "rooms", "pagination", "playResolve", "media");
    public static void main(String[] args) throws Exception {
        JsonObject config = JsonParser.parseString(Files.readString(Path.of(args[0]))).getAsJsonObject();
        JsonObject sources = JsonParser.parseString(Files.readString(Path.of(args[1]))).getAsJsonObject();
        adapter = sources.get("adapterVersion").getAsString();
        Map<String,RoomProvider> providers = new LinkedHashMap<>();
        LiveProviders.create().forEach(provider -> providers.put(provider.id(), provider));
        if (providers.size() != 34) throw new IllegalStateException("NATIVE_COVERAGE_MISMATCH");
        Map<String,JsonObject> rows = new LinkedHashMap<>();
        for (JsonElement value : config.getAsJsonArray("items")) {
            JsonObject row = value.getAsJsonObject();
            String id = row.get("id").getAsString();
            if (rows.put(id, row) != null) throw new IllegalArgumentException("DUPLICATE_PLATFORM");
            JsonObject connector = row.getAsJsonObject("connector");
            if (connector.get("type").getAsString().equals("rules"))
                providers.put(id, new LiveRuleProvider(id, row.get("name").getAsString(), connector.getAsJsonObject("rule")));
        }
        if (!rows.keySet().containsAll(LiveProviders.create().stream().map(RoomProvider::id).toList()))
            throw new IllegalArgumentException("MISSING_NATIVE_PLATFORM");
        ExecutorService pool = Executors.newFixedThreadPool(4, task -> {
            Thread thread = new Thread(task, "live-health"); thread.setDaemon(true); return thread;
        });
        List<Future<JsonObject>> tasks = new ArrayList<>();
        for (var entry : rows.entrySet())
            tasks.add(pool.submit(() -> check(entry.getValue(), providers.get(entry.getKey()))));
        JsonArray results = new JsonArray();
        int index = 0;
        try {
            for (var entry : rows.entrySet()) {
                JsonObject result;
                try { result = tasks.get(index).get(110, TimeUnit.SECONDS); }
                catch (Exception error) {
                    tasks.get(index).cancel(true);
                    result = base(entry.getKey());
                    result.addProperty("reason", "RUNNER_TIMEOUT");
                    result.getAsJsonObject("capabilities").addProperty("rooms", "fail");
                }
                results.add(result); index++;
                System.out.println(entry.getKey() + " " + result.get("reason") + " " + result.get("capabilities"));
            }
        } finally { pool.shutdownNow(); LiveMediaLease.closeAll(); }
        JsonObject report = new JsonObject();
        report.addProperty("adapterVersion", adapter);
        report.addProperty("detectorVersion", VERSION);
        report.addProperty("detectorSha256", java.util.HexFormat.of().formatHex(
                java.security.MessageDigest.getInstance("SHA-256").digest(Files.readAllBytes(Path.of(args[3])))));
        report.addProperty("scope", "adapter-api-and-bounded-media-bytes-no-decoder");
        report.add("platforms", results);
        Path target = Path.of(args[2]);
        Files.createDirectories(target.toAbsolutePath().getParent());
        Files.writeString(target, new GsonBuilder().setPrettyPrinting().create().toJson(report));
        System.exit(0);
    }
    private static JsonObject base(String id) {
        JsonObject row = new JsonObject(), caps = new JsonObject();
        CHECKS.forEach(key -> caps.addProperty(key, "not_run"));
        row.addProperty("id", id);
        row.addProperty("checkedAt", System.currentTimeMillis() / 1000);
        row.addProperty("adapterVersion", adapter);
        row.addProperty("detectorVersion", VERSION);
        String region = Objects.toString(System.getenv("LIVE_PROBE_REGION"), "unspecified");
        row.addProperty("region", region.matches("[a-zA-Z0-9_-]{1,64}") ? region : "unspecified");
        row.addProperty("reason", "NO_LIVE_SAMPLE");
        row.add("capabilities", caps);
        row.addProperty("decoder", "not_run");
        return row;
    }
    private static String result(Throwable error) {
        String message = Objects.toString(error.getMessage(), "");
        if (message.contains("RUNTIME_LIMITED_WEBVIEW")) return "runtime_limited";
        if (message.contains("LOGIN_REQUIRED")) return "login_required";
        if (message.contains("REGION_REQUIRED")) return "region_required";
        return "fail";
    }
    private static void diagnostic(JsonObject row, String stage, Exception error) {
        // Only allowlisted error classes/status codes; never serialize exception messages.
        String code = "ADAPTER_ERROR";
        String message = Objects.toString(error.getMessage(), "");
        if (message.matches("HTTP_[0-9]{3}")) code = message;
        else if (error instanceof javax.net.ssl.SSLException) code = "TLS_ERROR";
        else if (error instanceof java.net.UnknownHostException) code = "DNS_ERROR";
        else if (error instanceof java.io.InterruptedIOException) code = "NETWORK_TIMEOUT";
        else if (message.contains("RUNTIME_LIMITED_WEBVIEW")) code = "RUNTIME_LIMITED_WEBVIEW";
        else if (message.equals("INVALID_JSON") || message.equals("PAGE_SCHEMA_CHANGED")) code = "SCHEMA_ERROR";
        row.addProperty(stage + "Reason", code);
    }
    private static JsonObject check(JsonObject config, RoomProvider provider) {
        JsonObject row = base(config.get("id").getAsString()), caps = row.getAsJsonObject("capabilities");
        if (!config.get("enabled").getAsBoolean() || provider == null
                || provider.availability() == RoomProvider.Availability.RETIRED) {
            row.addProperty("reason", "CONFIG_DISABLED");
            return row;
        }
        try (CallTimeout timeout = new CallTimeout(85000)) {
            Thread worker = Thread.currentThread();
            Runnable restore = timeout.enter(); timeout.start(worker::interrupt);
            try {
                List<String> candidates = new ArrayList<>();
                if (provider.availability() == RoomProvider.Availability.ROOM_ONLY) {
                    for (String key : List.of("categories", "rooms", "pagination")) caps.addProperty(key, "not_applicable");
                    if (config.has("sampleRoom")) candidates.add(config.get("sampleRoom").getAsString());
                    else { caps.addProperty("playResolve", "sample_required"); row.addProperty("reason", "LIVE_SAMPLE_REQUIRED"); }
                } else {
                    try {
                        var categories = LiveOutput.categories(provider instanceof PlatformSupport platform
                                ? platform.fetchCategories() : provider.categories());
                        caps.addProperty("categories", categories.isEmpty() ? "empty" : "ok");
                        row.addProperty("categoryCount", categories.size());
                    } catch (Exception error) { caps.addProperty("categories", result(error)); diagnostic(row, "categories", error); }
                    try {
                        var first = LiveOutput.page(provider.id(), provider.rooms("", 1));
                        var live = first.rooms().stream().filter(room -> !room.adult()
                                && !Set.of("offline", "ended").contains(room.status())).toList();
                        caps.addProperty("rooms", live.isEmpty() ? "empty" : "ok");
                        row.addProperty("roomCount", live.size());
                        live.stream().limit(2).forEach(room -> candidates.add(room.id()));
                        if (!first.more()) caps.addProperty("pagination", "not_applicable");
                        else {
                            try {
                                var second = LiveOutput.page(provider.id(), provider.rooms("", 2));
                                Set<String> old = new HashSet<>(); first.rooms().forEach(room -> old.add(room.id()));
                                caps.addProperty("pagination", second.rooms().stream().anyMatch(room -> !old.contains(room.id()))
                                        ? "ok" : second.more() ? "fail" : "not_applicable");
                            } catch (Exception error) { caps.addProperty("pagination", result(error)); diagnostic(row, "pagination", error); }
                        }
                    } catch (Exception error) { caps.addProperty("rooms", result(error)); diagnostic(row, "rooms", error); }
                }
                boolean resolved = false, media = false;
                String resolveFailure = "fail";
                for (String candidate : candidates) {
                    if (Thread.currentThread().isInterrupted()) break;
                    try {
                        var play = LiveOutput.play(provider.play(candidate));
                        if (play.streams().isEmpty()) continue;
                        resolved = true;
                        for (var stream : play.streams().stream().limit(2).toList()) {
                            try {
                                Map<String,String> headers = new HashMap<>(play.headers()); headers.putAll(stream.headers());
                                if (BroadcastHttp.probe(stream.url(), headers)) { media = true; break; }
                            } catch (Exception ignored) {}
                        }
                    } catch (Exception error) { resolveFailure = result(error); diagnostic(row, "playResolve", error); }
                    if (media) break;
                }
                if (!candidates.isEmpty()) caps.addProperty("playResolve", resolved ? "ok" : resolveFailure);
                if (resolved) caps.addProperty("media", media ? "ok" : "fail");
                if (media) row.addProperty("reason", "MEDIA_BYTES_OK_DECODER_NOT_RUN");
                else if (!candidates.isEmpty()) row.addProperty("reason", "PLAYBACK_NOT_VERIFIED");
                if (caps.entrySet().stream().anyMatch(e -> e.getValue().getAsString().equals("runtime_limited")))
                    row.addProperty("reason", "RUNTIME_LIMITED_WEBVIEW");
            } finally { restore.run(); }
        } catch (Exception error) { row.addProperty("reason", "RUNNER_INTERRUPTED"); }
        finally { Thread.interrupted(); }
        return row;
    }
}
