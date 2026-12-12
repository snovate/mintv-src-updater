package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.io.IOException;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

/** Anonymous 17LIVE public directory, cursor paging, and live-stream resolver. */
class SeventeenLiveProvider extends PlatformSupport {
    private static final String ORIGIN = "https://17.live";
    private static final String API = "https://api-dsa.17app.co";
    private final Map<Integer, String> cursors = new HashMap<>();

    @Override public String id() { return "seventeenlive"; }
    @Override public String name() { return "17LIVE"; }
    @Override protected Map<String, String> headers() {
        return Map.of("User-Agent", UA, "Accept", "application/json, text/plain, */*",
                "Accept-Language", "ja-JP,ja;q=0.9,en;q=0.8",
                "Origin", ORIGIN, "Referer", ORIGIN + "/");
    }

    @Override protected List<Category> fetchCategories() {
        return List.of(new Category("recommend", "推荐"));
    }

    @Override public synchronized Page rooms(String category, int page) throws Exception {
        require(page >= 1 && page <= 1000, "INVALID_PAGE");
        require(category == null || category.isBlank() || category.equals("recommend"),
                "SEVENTEEN_CATEGORY_IDENTITY");
        if (page == 1) cursors.clear();
        String cursor = page == 1 ? "" : cursors.get(page);
        require(cursor != null, "SEVENTEEN_CURSOR_SEQUENCE");
        JsonObject root = get(url(API + "/api/v1/sections", Map.of(
                "count", "20", "typeTab", "2", "region", "JP", "cursor", cursor)));
        JsonArray sections = arr(root, "sections");
        require(root.has("sections") && sections.size() <= 80, "SEVENTEEN_DIRECTORY_SCHEMA");
        LinkedHashMap<String, Room> found = new LinkedHashMap<>();
        for (JsonElement sectionValue : sections) {
            if (!sectionValue.isJsonObject()) continue;
            JsonObject section = sectionValue.getAsJsonObject();
            String sectionId = str(section, "id");
            if (Set.of("TopBanner", "ArchiveVideo", "Vod").contains(sectionId)) continue;
            for (JsonElement gridValue : arr(section, "grids")) {
                if (!gridValue.isJsonObject()) continue;
                JsonObject stream = obj(gridValue.getAsJsonObject(), "stream");
                String id = numeric(first(stream, "liveStreamID", "id"));
                JsonObject owner = obj(stream, "userInfo");
                if (id.isEmpty() || asInt(stream, "status") != 2) continue;
                String userId = first(stream, "userID", "userId");
                if (!userId.equals(first(owner, "userID", "userId"))) continue;
                String title = first(stream, "caption");
                if (title.isBlank()) title = first(owner, "displayName", "openID");
                found.putIfAbsent(id, new Room(id(), id, title,
                        first(stream, "coverPhoto", "thumbnail", "cover"),
                        first(owner, "displayName", "openID"), false));
            }
        }
        String next = str(root, "cursor");
        if (!next.isBlank() && !next.equals(cursor) && next.length() <= 512) cursors.put(page + 1, next);
        else cursors.remove(page + 1);
        return new Page(List.copyOf(found.values()), cursors.containsKey(page + 1));
    }

    @Override public Play play(String room) throws Exception {
        String id = numeric(room);
        require(!id.isEmpty() && id.equals(room), "INVALID_ROOM_ID");
        JsonObject root = get(API + "/api/v1/lives/" + id);
        String responseId = numeric(str(root, "liveStreamID"));
        if (responseId.isEmpty()) responseId = numeric(str(obj(root, "data"), "liveStreamID"));
        require(responseId.equals(id), "SEVENTEEN_ROOM_IDENTITY");
        JsonObject data = root.has("liveStreamID") ? root : obj(root, "data");
        require(asInt(data, "status") == 2, "SEVENTEEN_NOT_LIVE");
        JsonObject pull = obj(data, "pullURLsInfo");
        JsonArray urls = arr(pull, "rtmpURLs");
        if (urls.isEmpty()) urls = arr(data, "rtmpUrls");
        Map<String, LinkedHashSet<String>> qualities = new LinkedHashMap<>();
        for (JsonElement item : urls) {
            if (!item.isJsonObject()) continue;
            JsonObject provider = item.getAsJsonObject();
            add(qualities, "Enhanced", first(provider, "urlQualityEnhancedHD"));
            add(qualities, "HD", first(provider, "urlLowBitrateHD", "webUrl", "url"));
            add(qualities, "H.264", first(provider, "url264"));
            add(qualities, "Standard", first(provider, "urlLowQuality", "webUrlLowQuality", "urlHighQuality"));
        }
        List<Stream> streams = new ArrayList<>();
        for (var entry : qualities.entrySet()) for (String value : entry.getValue())
            streams.add(new Stream(value, entry.getKey() + " · FLV"));
        require(!streams.isEmpty(), "SEVENTEEN_MEDIA_UNAVAILABLE");
        Map<String, String> playHeaders = Map.of("User-Agent", UA, "Origin", ORIGIN,
                "Referer", ORIGIN + "/");
        return playable(streams, playHeaders);
    }

    private static void add(Map<String, LinkedHashSet<String>> target, String quality, String raw) {
        if (raw == null || raw.isBlank() || raw.length() > 65536) return;
        okhttp3.HttpUrl parsed = okhttp3.HttpUrl.parse(raw);
        if (parsed == null || !parsed.host().endsWith(".17app.co") || !parsed.host().contains("pull-rtmp")
                || !parsed.encodedPath().toLowerCase(Locale.ROOT).endsWith(".flv")) return;
        target.computeIfAbsent(quality, ignored -> new LinkedHashSet<>()).add(raw);
    }

    private static int asInt(JsonObject object, String key) {
        try { return object.get(key).getAsInt(); } catch (RuntimeException ignored) { return -1; }
    }
    private static String numeric(String value) {
        return value != null && value.matches("[1-9][0-9]{0,19}") ? value : "";
    }
    private static String first(JsonObject object, String... keys) {
        for (String key : keys) {
            String value = str(object, key);
            if (!value.isBlank()) return value;
        }
        return "";
    }
}
