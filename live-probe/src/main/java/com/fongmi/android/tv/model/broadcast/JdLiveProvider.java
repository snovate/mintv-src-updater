package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.io.IOException;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

/** JD Live mobile-web catalogue and immediate-play API. */
class JdLiveProvider extends PlatformSupport {
    private static final String API = "https://api.m.jd.com/api";
    private static final String WEB = "https://lives.jd.com";
    private static final int PAGE_SIZE = 30;
    private final Map<Integer, Integer> cursors = new HashMap<>();
    private long sequenceTime;

    @Override public String id() { return "jdlive"; }
    @Override public String name() { return "京东直播"; }
    @Override protected Map<String, String> headers() {
        return Map.of("User-Agent", "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                        + "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148",
                "Accept", "application/json, text/plain, */*",
                "Origin", WEB, "Referer", WEB + "/");
    }
    @Override protected List<Category> fetchCategories() {
        return List.of(new Category("featured", "精选"));
    }

    @Override public synchronized Page rooms(String category, int page) throws Exception {
        require(page >= 1 && page <= 10000, "INVALID_PAGE");
        require(category == null || category.isBlank() || category.equals("featured"),
                "JD_CATEGORY_IDENTITY");
        if (page == 1) {
            cursors.clear();
            cursors.put(1, 0);
            sequenceTime = System.currentTimeMillis();
        }
        Integer offset = cursors.get(page);
        require(offset != null, "JD_CURSOR_SEQUENCE");
        String body = "{\"tabId\":1,\"currentCount\":\"" + offset + "\",\"page\":" + page
                + ",\"timestamp\":" + sequenceTime + "}";
        JsonObject root = get(url(API, Map.of("appid", "h5-live", "functionId", "liveListWithTabToM",
                "v", Long.toString(System.currentTimeMillis()), "body", body)));
        JsonObject data = responseData(root);
        JsonArray rows = arr(data, "list");
        List<Room> result = new ArrayList<>();
        Set<String> seen = new HashSet<>();
        for (JsonElement value : rows) {
            if (!value.isJsonObject()) continue;
            JsonObject card = value.getAsJsonObject();
            if (num(card, "templateType") != 1) continue;
            JsonObject row = obj(card, "data");
            String liveId = first(row, "liveId", "id");
            if (!liveId.matches("[1-9][0-9]{0,19}") || !liveId.equals(str(row, "id"))
                    || !seen.add(liveId)) continue;
            result.add(new Room(id(), liveId, first(row, "title", "userName"),
                    first(row, "indexImage", "userPic"), str(row, "userName"), false));
        }
        int next = integer(data, "currentCount", -1);
        require(next >= 0, "JD_CURSOR_SCHEMA");
        if (result.size() >= PAGE_SIZE) cursors.put(page + 1, next);
        else cursors.remove(page + 1);
        return new Page(List.copyOf(result), cursors.containsKey(page + 1));
    }

    @Override public Play play(String room) throws Exception {
        require(room.matches("[1-9][0-9]{0,19}"), "INVALID_ROOM_ID");
        JsonObject root = get(url(API, Map.of("appid", "h5-live", "functionId", "getImmediatePlayToM",
                "t", Long.toString(System.currentTimeMillis()), "body", "{\"liveId\":\"" + room + "\"}")));
        JsonObject data = responseData(root);
        require(str(data, "liveId").equals(room), "JD_ROOM_IDENTITY");
        require(integer(data, "status", -1) == 1, "JD_NOT_LIVE");
        String hls = media(data, "h5VideoUrl", ".m3u8");
        String flv = media(data, "videoUrl", ".flv");
        if (!hls.isEmpty() && !flv.isEmpty())
            require(streamKey(hls).equals(streamKey(flv)), "JD_MEDIA_IDENTITY");
        List<Stream> streams = new ArrayList<>();
        if (!flv.isEmpty()) streams.add(new Stream(flv, "FLV"));
        if (!hls.isEmpty()) streams.add(new Stream(hls, "HLS"));
        require(!streams.isEmpty(), "JD_MEDIA_UNAVAILABLE");
        return playable(streams, Map.of("User-Agent", headers().get("User-Agent"),
                "Origin", WEB, "Referer", WEB + "/"));
    }

    private static JsonObject responseData(JsonObject root) throws IOException {
        if (!"0".equals(str(root, "code")) || !"0".equals(str(root, "subCode")))
            throw new IOException("JD_API_REJECTED");
        JsonElement raw = root.get("data");
        if (raw != null && raw.isJsonPrimitive() && raw.getAsJsonPrimitive().isString()) {
            try { raw = JsonParser.parseString(raw.getAsString()); }
            catch (RuntimeException error) { throw new IOException("JD_DATA_SCHEMA", error); }
        }
        if (raw == null || !raw.isJsonObject()) throw new IOException("JD_DATA_SCHEMA");
        return raw.getAsJsonObject();
    }

    private static String media(JsonObject data, String key, String suffix) {
        String raw = str(data, key);
        okhttp3.HttpUrl parsed = okhttp3.HttpUrl.parse(raw);
        if (parsed == null || !parsed.isHttps() || !parsed.host().endsWith("jdcloud.com")
                || !parsed.encodedPath().startsWith("/live/")
                || !parsed.encodedPath().toLowerCase(Locale.ROOT).endsWith(suffix)) return "";
        return raw;
    }

    private static String streamKey(String raw) {
        okhttp3.HttpUrl parsed = okhttp3.HttpUrl.parse(raw);
        if (parsed == null || parsed.encodedPathSegments().isEmpty()) return "";
        String name = parsed.encodedPathSegments().get(parsed.encodedPathSegments().size() - 1);
        return name.replaceFirst("(?i)\\.(m3u8|flv)$", "");
    }

    private static int integer(JsonObject row, String key, int fallback) {
        try { return row.get(key).getAsInt(); } catch (RuntimeException ignored) { return fallback; }
    }
    private static String first(JsonObject row, String... keys) {
        for (String key : keys) {
            String value = str(row, key);
            if (!value.isBlank()) return value;
        }
        return "";
    }
}
