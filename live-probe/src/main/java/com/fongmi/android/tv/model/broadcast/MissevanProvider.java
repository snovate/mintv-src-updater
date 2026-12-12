package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

/** Public cat-ear directory: native catalogue/tag IDs and native page metadata. */
class MissevanProvider extends PlatformSupport {
    private static final String ORIGIN = "https://fm.missevan.com";
    public String id() { return "missevan"; }
    public String name() { return "猫耳 FM"; }
    protected Map<String,String> headers() {
        return Map.of("User-Agent", UA, "Referer", ORIGIN + "/", "Origin", ORIGIN);
    }
    private JsonObject info(String path) throws Exception {
        JsonObject root = get(ORIGIN + "/api/v2/" + path);
        require(root.has("code") && num(root, "code") == 0
                && root.has("info") && root.get("info").isJsonObject(), "MISSEVAN_RESPONSE");
        return root.getAsJsonObject("info");
    }
    protected List<Category> fetchCategories() throws Exception {
        Map<String,Category> out = new LinkedHashMap<>();
        for (JsonElement value : arr(info("meta/data"), "tabs")) {
            JsonObject tab = value.getAsJsonObject();
            String type = str(tab, "type"), id = str(tab, type + "_id"), name = str(tab, "name");
            require(Set.of("catalog", "tag").contains(type) && id.matches("[1-9][0-9]*")
                    && !name.isBlank(), "MISSEVAN_CATEGORY");
            out.putIfAbsent(type + ":" + id, new Category(type + ":" + id, name));
        }
        require(!out.isEmpty(), "MISSEVAN_CATEGORY");
        return List.copyOf(out.values());
    }
    public Page rooms(String category, int page) throws Exception {
        require(page > 0 && page <= 10000, "INVALID_PAGE");
        String query = "chatroom/open/list?p=" + page;
        if (!category.isEmpty()) {
            require(category.matches("(catalog|tag):[1-9][0-9]*"), "INVALID_CATEGORY");
            String[] parts = category.split(":");
            query += "&" + parts[0] + "_id=" + parts[1];
        }
        JsonObject body = info(query), pagination = obj(body, "pagination");
        require(num(pagination, "p") == page && num(pagination, "pagesize") == 20
                && pagination.has("maxpage") && body.has("Datas") && body.get("Datas").isJsonArray(),
                "MISSEVAN_PAGINATION");
        Map<String,Room> out = new LinkedHashMap<>();
        for (JsonElement value : arr(body, "Datas")) {
            JsonObject row = value.getAsJsonObject();
            if (num(obj(row, "status"), "open") != 1) continue;
            String room = str(row, "room_id");
            require(room.matches("[1-9][0-9]{0,17}"), "MISSEVAN_ROOM");
            out.putIfAbsent(room, new Room(id(), room, str(row, "name"),
                    picture(str(row, "cover_url")), str(row, "creator_username")));
        }
        return new Page(List.copyOf(out.values()), page < num(pagination, "maxpage"));
    }
    private static String picture(String value) {
        return value.startsWith("//") ? "https:" + value : value;
    }
    public Play play(String room) throws Exception {
        require(room.matches("[1-9][0-9]{0,17}"), "INVALID_ROOM_ID");
        JsonObject row = obj(info("live/" + room), "room");
        require(str(row, "room_id").equals(room), "MISSEVAN_ROOM_IDENTITY");
        require(num(obj(row, "status"), "open") == 1, "MISSEVAN_NOT_LIVE");
        List<Stream> out = new ArrayList<>();
        JsonObject channel = obj(row, "channel");
        for (String field : List.of("hls_pull_url", "flv_pull_url")) {
            String address = str(channel, field);
            if (address.isEmpty()) continue;
            okhttp3.HttpUrl parsed = okhttp3.HttpUrl.parse(address);
            require(parsed != null && (parsed.host().equals("bilivideo.com")
                    || parsed.host().endsWith(".bilivideo.com"))
                    && parsed.username().isEmpty() && parsed.password().isEmpty()
                    && parsed.encodedPath().endsWith(field.startsWith("hls") ? ".m3u8" : ".flv"),
                    "MISSEVAN_MEDIA");
            out.add(new Stream(parsed.newBuilder().scheme("https").build().toString(),
                    field.startsWith("hls") ? "HLS" : "FLV"));
        }
        return playable(out, headers());
    }
}
