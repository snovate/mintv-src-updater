package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

/** Six.cn live lobby and room resolver, retaining only durable room ids. */
class SixRoomProvider extends PlatformSupport {
    private static final String WEB = "https://v.6.cn";
    private static final String MEDIA = "https://wlive.6rooms.com";
    private static final int PAGE_SIZE = 30;
    private static final List<Category> TYPES = List.of(new Category("all", "全部"),
            new Category("song", "歌区"), new Category("dance", "舞区"),
            new Category("talk", "脱口秀"), new Category("face", "星颜"), new Category("party", "派对"));
    private volatile List<JsonObject> cached;
    private volatile long cachedAt;

    @Override public String id() { return "sixroom"; }
    @Override public String name() { return "六间房"; }
    @Override protected Map<String, String> headers() {
        return Map.of("User-Agent", UA, "Referer", WEB + "/", "Accept", "text/html,application/xhtml+xml,*/*");
    }
    protected String readPage(String address, Map<String, String> requestHeaders) throws Exception {
        return text(address, requestHeaders);
    }
    protected JsonObject sendForm(String address, String body, Map<String, String> requestHeaders) throws Exception {
        return post(address, body, requestHeaders);
    }
    @Override protected List<Category> fetchCategories() { return TYPES; }
    @Override public List<Category> categories() { return TYPES; }

    @Override public Page rooms(String category, int page) throws Exception {
        require(page >= 1 && page <= 10000, "INVALID_PAGE");
        String type = category == null || category.isBlank() ? "all" : category;
        Category selected = TYPES.stream().filter(item -> item.id().equals(type)).findFirst()
                .orElseThrow(() -> new java.io.IOException("SIXROOM_CATEGORY_IDENTITY"));
        List<JsonObject> all = directory();
        List<JsonObject> filtered = selected.id().equals("all") ? all : all.stream()
                .filter(item -> str(item, "anchor_area").equals(selected.name())).toList();
        int start = (page - 1) * PAGE_SIZE;
        if (start >= filtered.size()) return new Page(List.of(), false);
        int end = Math.min(filtered.size(), start + PAGE_SIZE);
        List<Room> result = new ArrayList<>();
        for (JsonObject row : filtered.subList(start, end)) {
            String roomId = first(row, "rid"), user = first(row, "uid");
            if (!roomId.matches("[1-9][0-9]{1,12}") || !user.matches("[1-9][0-9]{1,12}")) continue;
            result.add(new Room(id(), roomId, first(row, "livetitle", "userMood", "username"),
                    image(first(row, "pospic", "pic", "pospic_sp")), str(row, "username"), false));
        }
        return new Page(List.copyOf(result), end < filtered.size());
    }

    private List<JsonObject> directory() throws Exception {
        List<JsonObject> value = cached;
        long now = System.currentTimeMillis();
        if (value != null && now - cachedAt < 90_000) return value;
        synchronized (this) {
            if (cached != null && System.currentTimeMillis() - cachedAt < 90_000) return cached;
            String html = readPage(WEB + "/", headers());
            JsonObject root = JsonParser.parseString(objectAfter(html, "window.__SMARTY_ALL_VARIABLES__ = ")).getAsJsonObject();
            JsonElement raw = root.get("typeList");
            if (raw != null && raw.isJsonPrimitive() && raw.getAsJsonPrimitive().isString())
                raw = JsonParser.parseString(raw.getAsString());
            require(raw != null && raw.isJsonArray(), "SIXROOM_DIRECTORY_SCHEMA");
            LinkedHashMap<String, JsonObject> unique = new LinkedHashMap<>();
            for (JsonElement item : raw.getAsJsonArray()) {
                if (!item.isJsonObject()) continue;
                JsonObject row = item.getAsJsonObject();
                String room = first(row, "rid"), user = first(row, "uid");
                if (room.matches("[1-9][0-9]{1,12}") && user.matches("[1-9][0-9]{1,12}"))
                    unique.putIfAbsent(room, row);
            }
            require(!unique.isEmpty(), "SIXROOM_DIRECTORY_EMPTY_OR_SCHEMA");
            cached = List.copyOf(unique.values());
            cachedAt = System.currentTimeMillis();
            return cached;
        }
    }

    @Override public Play play(String roomId) throws Exception {
        require(roomId != null && roomId.matches("[1-9][0-9]{1,12}"), "SIXROOM_ROOM_ID");
        String watch = WEB + "/" + roomId;
        String html = readPage(watch, headers());
        String canonical = org.jsoup.Jsoup.parse(html).selectFirst("link[rel=canonical]") == null ? ""
                : org.jsoup.Jsoup.parse(html).selectFirst("link[rel=canonical]").attr("href");
        require(canonical.contains("/" + roomId), "SIXROOM_ROOM_IDENTITY");
        java.util.regex.Matcher matcher = java.util.regex.Pattern.compile(
                "\\brid\\s*:\\s*['\"]([1-9][0-9]{1,12})['\"]\\s*,\\s*roomid\\s*:\\s*['\"]"
                        + java.util.regex.Pattern.quote(roomId) + "['\"]").matcher(html);
        require(matcher.find(), "SIXROOM_USER_ID_MISSING");
        String user = matcher.group(1);
        String body = "av=3.1&encpass=&logiuid=&project=v6iphone&rate=1&rid=&ruid="
                + URLEncoder.encode(user, StandardCharsets.UTF_8);
        JsonObject root = sendForm(WEB + "/coop/mobile/index.php?padapi=coop-mobile-inroom.php", body,
                Map.of("User-Agent", "ios/7.830 (ios 17.0; iPhone 15)",
                        "Accept", "application/json,text/plain,*/*", "Referer", WEB + "/"));
        require(str(root, "flag").equals("001"), "SIXROOM_ACCESS_OR_OFFLINE");
        JsonObject content = obj(root, "content"), roomInfo = obj(content, "roominfo"),
                live = obj(content, "liveinfo");
        require(str(roomInfo, "rid").equals(roomId) && str(roomInfo, "id").equals(user),
                "SIXROOM_ROOM_IDENTITY");
        String liveId = first(live, "id"), title = str(live, "flvtitle");
        require(liveId.matches("[1-9][0-9]{1,12}")
                && title.matches("v" + user + "-" + liveId + "(-many)?"), "SIXROOM_NOT_LIVE");
        String media = MEDIA + "/httpflv/" + title + ".flv";
        return playable(List.of(new Stream(media, "FLV")), Map.of("User-Agent",
                "ios/7.830 (ios 17.0; iPhone 15)", "Origin", WEB, "Referer", watch));
    }

    private static String image(String value) {
        if (value.startsWith("//")) value = "https:" + value;
        if (value.startsWith("http://")) value = "https://" + value.substring(7);
        okhttp3.HttpUrl parsed = okhttp3.HttpUrl.parse(value);
        return parsed != null && parsed.isHttps() ? value : "";
    }
    private static String first(JsonObject row, String... keys) {
        for (String key : keys) { String value = str(row, key); if (!value.isBlank()) return value; }
        return "";
    }
}
