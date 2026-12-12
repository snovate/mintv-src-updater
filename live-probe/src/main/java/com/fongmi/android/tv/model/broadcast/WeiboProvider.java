package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

/** Public Weibo live recommendation snapshot. The source has no directory cursor. */
class WeiboProvider extends PlatformSupport {
    private static final String ORIGIN = "https://weibo.com";

    @Override public String id() { return "weibo"; }
    @Override public String name() { return "微博直播"; }

    @Override protected Map<String, String> headers() {
        return Map.of("User-Agent", UA, "Referer", ORIGIN + "/l/wblive/");
    }

    @Override protected List<Category> fetchCategories() {
        return List.of(new Category("live", "公开推荐"));
    }

    @Override public Page rooms(String category, int page) throws Exception {
        require(category.isEmpty() || category.equals("live"), "INVALID_CATEGORY");
        require(page > 0 && page <= 10000, "INVALID_PAGE");
        if (page > 1) return new Page(List.of(), false);

        JsonObject root = get(ORIGIN + "/l/!/2/wblive/pc_recommend/list.json?count=100&uid=");
        JsonObject data = obj(root, "data");
        require(num(root, "code") == 100000 && num(root, "error_code") == 0
                && data.has("data") && data.get("data").isJsonArray(), "WEIBO_DIRECTORY_SCHEMA");
        List<Room> result = new ArrayList<>();
        Set<String> seen = new HashSet<>();
        for (JsonElement value : arr(data, "data")) {
            JsonObject row = value.getAsJsonObject();
            String liveId = str(row, "liveid");
            String owner = str(row, "uid");
            require(validLiveId(liveId) && owner.matches("[1-9][0-9]{0,15}"), "WEIBO_ROOM_IDENTITY");
            if (!seen.add(liveId)) continue;
            result.add(new Room(id(), liveId, str(row, "nickname"), str(row, "cover"), owner));
        }
        return new Page(List.copyOf(result), false);
    }

    @Override public Play play(String room) throws Exception {
        require(validLiveId(room), "INVALID_ROOM_ID");
        JsonObject root = get(url(ORIGIN + "/l/!/2/wblive/room/show_pc_live.json",
                Map.of("live_id", room)));
        JsonObject data = obj(root, "data");
        JsonObject user = obj(data, "user");
        require(num(root, "code") == 100000 && num(root, "error_code") == 0
                && str(data, "liveId").equals(room)
                && num(data, "status") == 1
                && num(data, "play_switch") == 1
                && data.has("watch_limit") && num(data, "watch_limit") == 0
                && data.has("pay_live_status") && num(data, "pay_live_status") == 0
                && !str(user, "uid").isBlank(), "WEIBO_NOT_PUBLIC_LIVE");
        List<Stream> streams = new ArrayList<>();
        String flv = str(data, "live_origin_flv_url");
        String hls = str(data, "live_origin_hls_url");
        if (!flv.isBlank()) streams.add(new Stream(flv, "原画 FLV"));
        if (!hls.isBlank()) streams.add(new Stream(hls, "原画 HLS"));
        return playable(streams, headers());
    }

    private static boolean validLiveId(String value) {
        return value.matches("(?:1022:232132[0-9]{16}|1042152:[0-9a-f]{32})");
    }
}
