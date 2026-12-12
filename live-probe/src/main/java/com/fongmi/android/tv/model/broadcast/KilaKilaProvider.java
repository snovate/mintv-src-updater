package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.io.IOException;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

/** KilaKila public timeline adapter. Durable user ids are not confused with live room ids. */
class KilaKilaProvider extends PlatformSupport {
    private static final String API = "https://live.kilakila.cn";
    private static final String MEDIA_HOST = "pull.live.hongrenshuo.com.cn";
    private static final int PAGE_SIZE = 30;

    @Override public String id() { return "kilakila"; }
    @Override public String name() { return "KilaKila"; }
    @Override protected Map<String, String> headers() {
        return Map.of("User-Agent", UA, "Referer", API + "/", "Accept", "application/json, text/plain, */*");
    }
    @Override protected List<Category> fetchCategories() {
        return List.of(new Category("0", "热门"), new Category("107", "新人"));
    }

    @Override public List<Category> categories() throws Exception {
        // The category ids are the platform's stable public timeline types; room
        // results themselves are still obtained live and paginated on demand.
        return fetchCategories();
    }

    @Override public Page rooms(String category, int page) throws Exception {
        require(page >= 1 && page <= 100000, "INVALID_PAGE");
        String type = category == null || category.isBlank() ? "0" : category;
        require(type.equals("0") || type.equals("107"), "KILAKILA_CATEGORY_IDENTITY");
        JsonObject root = get(url(API + "/pcLive/timeline", Map.of("tag", "0", "type", type,
                "genderType", "0", "pageNo", Integer.toString(page), "pageSize", Integer.toString(PAGE_SIZE))));
        require(num(root, "code") == 200, "KILAKILA_API_REJECTED");
        JsonObject data = obj(obj(root, "data"), "body");
        require(num(obj(data, "h"), "code") == 200 && "true".equalsIgnoreCase(str(obj(data, "h"), "success")),
                "KILAKILA_TIMELINE_SCHEMA");
        data = obj(data, "b");
        require(num(data, "pageNo") == page && num(data, "pageSize") == PAGE_SIZE
                && data.has("isLastPage") && data.get("isLastPage").isJsonPrimitive(), "KILAKILA_PAGE_SCHEMA");
        JsonArray rows = arr(data, "data");
        List<Room> rooms = new ArrayList<>();
        Set<String> seen = new HashSet<>();
        for (JsonElement value : rows) {
            if (!value.isJsonObject()) continue;
            JsonObject row = value.getAsJsonObject();
            int kind = num(row, "dataType");
            if (kind != 8 && !(type.equals("107") && kind == 2)) continue;
            JsonObject live = obj(row, "roomResq"), owner = obj(row, "userResp");
            String roomId = first(live, "roomIdStr", "roomId"), userId = first(live, "uid", "userId");
            if (!roomId.matches("[1-9][0-9]{0,31}") || !userId.matches("[1-9][0-9]{0,31}")
                    || !userId.equals(first(owner, "id", "uid")) || !seen.add(userId)) continue;
            String title = str(live, "title"), nick = str(owner, "nickname");
            if (title.isBlank() || nick.isBlank()) continue;
            rooms.add(new Room(id(), userId, title, image(first(live, "backPic", "defaultBackgroundPicUrl")),
                    nick, false));
        }
        return new Page(List.copyOf(rooms), !data.get("isLastPage").getAsBoolean());
    }

    @Override public Play play(String userId) throws Exception {
        require(userId != null && userId.matches("[1-9][0-9]{0,31}"), "KILAKILA_USER_ID");
        JsonObject root = get(url("https://live.hongrenshuo.com.cn/Tg/personalH5", Map.of("uid", userId)));
        // Room playback is resolved from the owner's current room to avoid
        // replaying stale broadcast ids from a directory snapshot.
        JsonObject profile = obj(root, "data");
        require(num(root, "code") == 200, "KILAKILA_PROFILE_REJECTED");
        JsonObject card = obj(profile, "liveCard");
        require(first(card, "uid", "userId").equals(userId), "KILAKILA_ROOM_IDENTITY");
        String roomId = first(card, "roomIdStr", "roomId");
        require(roomId.matches("[1-9][0-9]{0,31}") && num(card, "status") == 4
                && num(card, "goldPrice") == 0, "KILAKILA_NOT_PUBLIC_LIVE");
        JsonObject detail = get(url(API + "/LiveRoom/getRoomInfo", Map.of("roomId", roomId)));
        require(num(obj(detail, "h"), "code") == 200
                && "true".equalsIgnoreCase(str(obj(detail, "h"), "success")), "KILAKILA_DETAIL_SCHEMA");
        JsonObject live = obj(detail, "b"), owner = obj(live, "userInfo");
        require(str(live, "roomIdStr").equals(roomId) && str(live, "uid").equals(userId)
                && str(owner, "id").equals(userId) && num(live, "status") == 4, "KILAKILA_DETAIL_IDENTITY");
        List<Stream> streams = new ArrayList<>();
        addMedia(streams, str(live, "flvPlayUrl"), "FLV", roomId, ".flv");
        addMedia(streams, str(live, "hlsPlayUrl"), "HLS", roomId, ".m3u8");
        require(!streams.isEmpty(), "KILAKILA_MEDIA_UNAVAILABLE");
        return playable(streams, headers());
    }

    private static void addMedia(List<Stream> streams, String raw, String name, String room, String ext) {
        okhttp3.HttpUrl parsed = okhttp3.HttpUrl.parse(raw);
        if (parsed == null || !parsed.isHttps() || !parsed.host().equals(MEDIA_HOST)
                || !parsed.encodedPath().equals("/hrs/" + room + ext)
                || parsed.queryParameter("auth_key") == null || parsed.queryParameter("auth_key").isBlank()) return;
        streams.add(new Stream(raw, name));
    }
    private static String image(String raw) {
        okhttp3.HttpUrl parsed = okhttp3.HttpUrl.parse(raw);
        return parsed != null && (parsed.scheme().equals("https") || parsed.scheme().equals("http")) ? raw : "";
    }
    private static String first(JsonObject row, String... keys) {
        for (String key : keys) { String value = str(row, key); if (!value.isBlank()) return value; }
        return "";
    }
}
