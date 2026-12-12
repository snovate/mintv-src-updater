package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

/** AcFun public directory and anonymous visitor playback handshake. */
class AcfunProvider extends PlatformSupport {
    private static final String ORIGIN = "https://live.acfun.cn";
    private String device, user, token;
    private long sessionAt;
    public String id() { return "acfun"; }
    public String name() { return "AcFun"; }
    protected Map<String,String> headers() {
        return Map.of("User-Agent", UA, "Referer", ORIGIN + "/", "Origin", ORIGIN);
    }
    protected JsonObject send(String address, String form, Map<String,String> headers) throws Exception {
        return post(address, form, headers);
    }
    private JsonObject directory(String cursor, int size, String category) throws Exception {
        Map<String,String> params = new LinkedHashMap<>();
        params.put("count", "" + size);
        params.put("pcursor", cursor);
        if (!category.isEmpty()) {
            require(category.matches("[0-9]+:[1-9][0-9]*"), "INVALID_CATEGORY");
            String[] parts = category.split(":");
            params.put("filters", "[{\"filterType\":" + parts[0] + ",\"filterId\":" + parts[1] + "}]");
        }
        JsonObject root = get(url(ORIGIN + "/api/channel/list", params));
        JsonObject body = root.has("channelListData") ? obj(root, "channelListData") : root;
        require(body.has("result") && num(body, "result") == 0 && body.has("pcursor")
                && body.has("liveList") && body.get("liveList").isJsonArray(), "ACFUN_DIRECTORY");
        return root;
    }
    protected List<Category> fetchCategories() throws Exception {
        JsonObject root = directory("", 1, "");
        Map<String,Category> out = new LinkedHashMap<>();
        for (JsonElement group : arr(obj(root, "channelFilters"), "liveChannelDisplayFilters"))
            for (JsonElement value : arr(group.getAsJsonObject(), "displayFilters")) {
                JsonObject row = value.getAsJsonObject();
                String type = str(row, "filterType"), id = str(row, "filterId"), name = str(row, "name");
                if (id.equals("0")) continue;
                require(type.matches("[0-9]+") && id.matches("[1-9][0-9]*") && !name.isBlank(), "ACFUN_CATEGORY");
                out.putIfAbsent(type + ":" + id, new Category(type + ":" + id, name));
            }
        require(!out.isEmpty(), "ACFUN_CATEGORY");
        return List.copyOf(out.values());
    }
    public Page rooms(String category, int page) throws Exception {
        require(page > 0 && page <= 20, "INVALID_PAGE");
        String cursor = "";
        Set<String> seen = new HashSet<>();
        for (int current = 1; current <= page; current++) {
            JsonObject root = directory(cursor, 30, category);
            JsonObject body = root.has("channelListData") ? obj(root, "channelListData") : root;
            String next = str(body, "pcursor");
            boolean more = !next.isEmpty() && !next.equals("no_more") && seen.add(next);
            if (current != page) {
                if (!more) return new Page(List.of(), false);
                cursor = next;
                continue;
            }
            Map<String,Room> out = new LinkedHashMap<>();
            for (JsonElement value : arr(body, "liveList")) {
                JsonObject row = value.getAsJsonObject(), owner = obj(row, "user");
                String id = str(row, "authorId");
                require(id.matches("[1-9][0-9]{0,19}") && str(owner, "id").equals(id), "ACFUN_ROOM_IDENTITY");
                if (str(row, "liveId").isEmpty() || str(row, "streamName").isEmpty()) continue;
                JsonArray covers = arr(row, "coverUrls");
                out.putIfAbsent(id, new Room(id(), id, str(row, "title"),
                        covers.isEmpty() ? "" : covers.get(0).getAsString(), str(owner, "name")));
            }
            return new Page(List.copyOf(out.values()), more);
        }
        return new Page(List.of(), false);
    }
    private synchronized void login() throws Exception {
        if (token != null && System.currentTimeMillis() - sessionAt < 300000) return;
        device = "web_" + UUID.randomUUID().toString().replace("-", "").substring(0, 16);
        Map<String,String> requestHeaders = new HashMap<>(headers());
        requestHeaders.put("Cookie", "_did=" + device + ";");
        JsonObject root = send("https://id.app.acfun.cn/rest/app/visitor/login",
                "sid=acfun.api.visitor", requestHeaders);
        require(root.has("result") && num(root, "result") == 0, "ACFUN_VISITOR");
        user = str(root, "userId"); token = str(root, "acfun.api.visitor_st");
        require(user.matches("[1-9][0-9]{0,19}") && !token.isEmpty(), "ACFUN_VISITOR_SCHEMA");
        sessionAt = System.currentTimeMillis();
    }
    public synchronized Play play(String room) throws Exception {
        require(room.matches("[1-9][0-9]{0,19}"), "INVALID_ROOM_ID");
        JsonObject live = get(ORIGIN + "/api/live/info?authorId=" + room);
        require(live.has("result") && num(live, "result") == 0
                && str(live, "authorId").equals(room) && str(obj(live, "user"), "id").equals(room),
                "ACFUN_ROOM_IDENTITY");
        require(!str(live, "liveId").isEmpty() && !str(live, "streamName").isEmpty(), "ACFUN_NOT_LIVE");
        require(str(live, "paidShowUuid").isEmpty()
                || str(live, "paidShowUserBuyStatus").equals("true"), "ACFUN_PAID");
        login();
        JsonObject root = send(url("https://api.kuaishouzt.com/rest/zt/live/web/startPlay", Map.of(
                "subBiz", "mainApp", "kpn", "ACFUN_APP", "kpf", "PC_WEB",
                "userId", user, "did", device, "acfun.api.visitor_st", token)),
                "authorId=" + room + "&pullStreamType=FLV", headers());
        if (num(root, "result") != 1) { token = null; require(false, "ACFUN_START_PLAY"); }
        JsonObject data = obj(root, "data");
        require(str(data, "liveId").equals(str(live, "liveId")), "ACFUN_BROADCAST_CHANGED");
        JsonElement raw = data.get("videoPlayRes");
        require(raw != null, "ACFUN_MEDIA_SCHEMA");
        JsonObject playback = raw.isJsonObject() ? raw.getAsJsonObject()
                : JsonParser.parseString(raw.getAsString()).getAsJsonObject();
        List<Stream> lines = new ArrayList<>();
        for (JsonElement manifest : arr(playback, "liveAdaptiveManifest"))
            for (JsonElement entry : arr(obj(manifest.getAsJsonObject(), "adaptationSet"), "representation")) {
                JsonObject row = entry.getAsJsonObject();
                if (str(row, "hidden").equals("true")) continue;
                lines.add(new Stream(str(row, "url"), str(row, "name")));
            }
        return playable(lines, headers());
    }
}
