package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import java.util.regex.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

/** CC's current Dashen catalogue; replay cards are not live broadcasts. */
class CcProvider extends PlatformSupport {
    private static final String CONFIG = "67b32cdd1801fc391a6c2657";
    public String id() { return "cc"; }
    public String name() { return "网易CC"; }
    protected Map<String,String> headers() {
        return Map.of("User-Agent", UA, "Referer", "https://ds.163.com/glive/", "Origin", "https://ds.163.com");
    }
    protected JsonObject configuration() throws Exception {
        return postJson("https://inf-act.ds.163.com/v1/act-web/pageConf/commonAppConfig",
                "{\"id\":\"" + CONFIG + "\"}", headers());
    }
    protected List<Category> fetchCategories() throws Exception {
        JsonObject games = get("https://inf.ds.163.com/v1/web/game-center/basic/base-info-list/by-type?gameType=NETEASE");
        JsonObject config = configuration();
        require(num(games, "code") == 200 && num(config, "code") == 200, "CC_CATEGORY_RESPONSE");
        Map<String,String> names = new HashMap<>();
        for (JsonElement value : arr(games, "result")) {
            JsonObject row = value.getAsJsonObject();
            names.put(str(row, "appKey"), str(row, "name"));
        }
        JsonObject root = obj(config, "result");
        require(str(root, "id").equals(CONFIG), "CC_CONFIG_IDENTITY");
        List<Category> out = new ArrayList<>();
        if (str(root, "hidden").equals("true")) return List.of();
        for (JsonElement group : arr(root, "itemList")) {
            JsonObject parent = group.getAsJsonObject();
            if (!str(parent, "name").equals("直播入口列表") || str(parent, "hidden").equals("true")) continue;
            for (JsonElement value : arr(parent, "itemList")) {
                JsonObject row = value.getAsJsonObject();
                if (str(row, "hidden").equals("true")) continue;
                okhttp3.HttpUrl link = okhttp3.HttpUrl.parse(str(row, "content"));
                require(link != null && link.isHttps() && link.host().equals("cc.163.com"), "CC_CATEGORY_URL");
                Matcher match = Pattern.compile("^/n/ds_category/([1-9][0-9]{0,15})/$").matcher(link.encodedPath());
                String name = names.get(str(row, "name"));
                require(name != null && !name.isBlank(), "CC_CATEGORY_NAME");
                if (match.matches()) out.add(new Category(match.group(1), name));
                else {
                    match = Pattern.compile("^/([1-9][0-9]{0,15})/$").matcher(link.encodedPath());
                    require(match.matches(), "CC_CATEGORY_ROUTE");
                    out.add(new Category("official:" + match.group(1), name));
                }
            }
        }
        require(!out.isEmpty(), "CC_CATEGORY_EMPTY");
        return List.copyOf(out);
    }
    public Page rooms(String category, int page) throws Exception {
        require(page > 0 && page <= 10000, "INVALID_PAGE");
        if (category.startsWith("official:")) {
            if (page > 1) return new Page(List.of(), false);
            JsonObject room = detail(category.substring(9));
            return new Page(onAir(room) ? List.of(card(room, "ccid")) : List.of(), false);
        }
        require(category.isEmpty() || category.matches("[1-9][0-9]{0,15}"), "INVALID_CATEGORY");
        String game = category.isEmpty() ? "live" : category;
        JsonObject root = get("https://cc.163.com/api/category/" + game
                + "/?format=json&tag_id=0&start=" + ((page - 1) * 30) + "&size=30");
        require(str(root, "gametype").equals(game) && root.has("lives")
                && root.get("lives").isJsonArray(), "CC_DIRECTORY_SCHEMA");
        List<Room> out = new ArrayList<>();
        JsonArray rows = arr(root, "lives");
        for (JsonElement value : rows) {
            JsonObject row = value.getAsJsonObject();
            if (onAir(row)) out.add(card(row, "cuteid"));
        }
        return new Page(List.copyOf(out), rows.size() >= 30);
    }
    private boolean onAir(JsonObject row) {
        return num(row, "status") == 1 && !str(row, "title").stripLeading().startsWith("【重播】");
    }
    private Room card(JsonObject row, String key) throws Exception {
        String id = str(row, key);
        require(id.matches("[1-9][0-9]{0,31}"), "CC_ROOM_IDENTITY");
        return new Room(id(), id, str(row, "title"), str(row, "cover"), str(row, "nickname"));
    }
    private JsonObject detail(String room) throws Exception {
        require(room.matches("[1-9][0-9]{0,31}"), "INVALID_ROOM_ID");
        JsonObject anchor = get("https://api.cc.163.com/v1/activitylives/anchor/lives?anchor_ccid=" + room);
        String channel = str(obj(obj(anchor, "data"), room), "channel_id");
        require(channel.matches("[1-9][0-9]*"), "CC_CHANNEL_ID");
        JsonArray rows = arr(get("https://cc.163.com/live/channel/?channelids=" + channel + "&anchor_ccid=" + room), "data");
        require(rows.size() == 1 && rows.get(0).isJsonObject(), "CC_DETAIL_SCHEMA");
        JsonObject row = rows.get(0).getAsJsonObject();
        require(str(row, "ccid").equals(room), "CC_ROOM_IDENTITY");
        return row;
    }
    public Play play(String room) throws Exception {
        JsonObject row = detail(room);
        require(onAir(row), "CC_NOT_LIVE");
        JsonElement raw = row.has("quickplay") && !row.get("quickplay").isJsonNull()
                ? row.get("quickplay") : row.get("stream_list");
        require(raw != null && raw.isJsonObject(), "CC_MEDIA_SCHEMA");
        JsonObject tiers = raw.getAsJsonObject();
        boolean absolute = tiers.has("resolution");
        if (absolute) tiers = obj(tiers, "resolution");
        List<Stream> lines = new ArrayList<>();
        for (var entry : tiers.entrySet()) {
            if (!entry.getValue().isJsonObject()) continue;
            JsonObject cdns = obj(entry.getValue().getAsJsonObject(), absolute ? "cdn" : "CDN_FMT");
            for (var cdn : cdns.entrySet()) {
                if (!cdn.getValue().isJsonPrimitive()) continue;
                String value = cdn.getValue().getAsString(), address = value;
                if (value.startsWith("//")) address = "https:" + value;
                else if (!absolute && !value.startsWith("http://") && !value.startsWith("https://")) {
                    String base = str(row, "m3u8");
                    address = base + (value.isEmpty() ? "" : (base.contains("?") ? "&" : "?")
                            + value.replaceFirst("^[?&]+", ""));
                }
                lines.add(new Stream(address, entry.getKey() + " · " + cdn.getKey()));
            }
        }
        return playable(lines, headers());
    }
}
