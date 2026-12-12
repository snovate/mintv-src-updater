package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

/** CHZZK cursor directory; never invents numeric category or offset endpoints. */
class ChzzkProvider extends PlatformSupport {
    private static final String API = "https://api.chzzk.naver.com";
    public String id() { return "chzzk"; }
    public String name() { return "CHZZK"; }
    protected Map<String,String> headers() {
        return Map.of("User-Agent", UA, "Referer", "https://chzzk.naver.com/",
                "Origin", "https://chzzk.naver.com");
    }
    protected List<Category> fetchCategories() throws Exception {
        content(API + "/service/v1/lives?size=1");
        return List.of(new Category("popular", "热门"));
    }
    private JsonObject content(String endpoint) throws Exception {
        JsonObject root = get(endpoint);
        require(num(root, "code") == 200 && root.has("content")
                && root.get("content").isJsonObject(), "CHZZK_RESPONSE_SCHEMA");
        return root.getAsJsonObject("content");
    }
    public Page rooms(String category, int page) throws Exception {
        require(category.isEmpty() || category.equals("popular"), "INVALID_CATEGORY");
        require(page > 0 && page <= 20, "INVALID_PAGE");
        JsonObject cursor = null;
        Set<String> cursors = new HashSet<>();
        for (int current = 1; current <= page; current++) {
            Map<String,String> query = new LinkedHashMap<>();
            query.put("size", cursor == null ? "30" : "31");
            if (cursor != null) {
                query.put("concurrentUserCount", str(cursor, "concurrentUserCount"));
                query.put("liveId", str(cursor, "liveId"));
            }
            JsonObject response = content(url(API + "/service/v1/lives", query));
            require(response.has("data") && response.get("data").isJsonArray(), "CHZZK_LIST_SCHEMA");
            List<Room> out = new ArrayList<>();
            String boundary = cursor == null ? "" : str(cursor, "liveId");
            for (JsonElement value : arr(response, "data")) {
                JsonObject row = value.getAsJsonObject(), channel = obj(row, "channel");
                if (!boundary.isEmpty() && boundary.equals(str(row, "liveId"))) continue;
                String id = str(channel, "channelId");
                require(id.matches("[0-9a-fA-F]{32}"), "CHZZK_ROOM_IDENTITY");
                String cover = str(row, "liveImageUrl").replace("{type}", "480");
                if (cover.isEmpty()) cover = str(row, "defaultThumbnailImageUrl");
                boolean adult = row.has("adult") && row.get("adult").getAsBoolean();
                out.add(new Room(id(), id, str(row, "liveTitle"), cover, str(channel, "channelName"), adult));
                if (out.size() == 30) break;
            }
            JsonObject next = obj(obj(response, "page"), "next");
            boolean more = !out.isEmpty() && next.has("liveId") && next.has("concurrentUserCount")
                    && cursors.add(next.toString());
            if (current == page) return new Page(List.copyOf(out), more);
            if (!more) return new Page(List.of(), false);
            cursor = next;
        }
        return new Page(List.of(), false);
    }
    public Play play(String room) throws Exception {
        require(room.matches("[0-9a-fA-F]{32}"), "INVALID_ROOM_ID");
        JsonObject live = content(API + "/service/v3.1/channels/" + room + "/live-detail");
        require(str(obj(live, "channel"), "channelId").equals(room), "CHZZK_ROOM_IDENTITY");
        require(str(live, "status").equals("OPEN"), "房间未开播");
        require(!live.has("krOnlyViewing") || !live.get("krOnlyViewing").getAsBoolean(), "CHZZK_REGION_REQUIRED");
        if (live.has("adult") && live.get("adult").getAsBoolean())
            require(LivePlatformEnvironment.adultUnlocked(), "ADULT_ACCESS_REQUIRED");
        JsonObject playback = JsonParser.parseString(str(live, "livePlaybackJson")).getAsJsonObject();
        List<Stream> lines = new ArrayList<>();
        for (JsonElement element : arr(playback, "media")) {
            JsonObject media = element.getAsJsonObject();
            if (str(media, "protocol").equals("HLS"))
                lines.add(new Stream(str(media, "path"), str(media, "mediaId")));
        }
        return playable(lines, headers());
    }
}
