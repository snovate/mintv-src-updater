package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

final class DouyuProvider extends PlatformSupport {
    public String id() { return "douyu"; }
    public String name() { return "斗鱼"; }
    protected Map<String, String> headers() { return Map.of("User-Agent", UA, "Referer", "https://www.douyu.com/"); }
    protected List<Category> fetchCategories() throws Exception {
        JsonObject data = obj(get("https://m.douyu.com/api/cate/list"),"data");
        Map<String, String> parents = new HashMap<>();
        for (JsonElement e : arr(data,"cate1Info")) {
            JsonObject p = e.getAsJsonObject(); parents.put(str(p,"cate1Id"),str(p,"cate1Name"));
        }
        List<Category> out = new ArrayList<>();
        for (JsonElement e : arr(data,"cate2Info")) {
            JsonObject c = e.getAsJsonObject();
            out.add(new Category(str(c,"cate2Id"), parents.getOrDefault(str(c,"cate1Id"),"") + "/" + str(c,"cate2Name")));
        }
        return out;
    }
    public Page rooms(String category, int page) throws Exception {
        String endpoint = category.isEmpty() ? "https://www.douyu.com/japi/weblist/apinc/allpage/6/" + page
                : "https://www.douyu.com/gapi/rkc/directory/mixList/2_" + category + "/" + page;
        JsonObject response = get(endpoint);
        require(!response.has("error") || num(response,"error") == 0, "DOUYU_LIST_ERROR");
        JsonObject data = obj(response,"data");
        List<Room> out = new ArrayList<>();
        for (JsonElement e : arr(data,"rl")) {
            JsonObject r = e.getAsJsonObject();
            if (num(r,"type") != 1) continue;
            out.add(new Room(id(),str(r,"rid"),str(r,"rn"),str(r,"rs16"),str(r,"nn")));
        }
        return new Page(out, page < num(data,"pgcnt"));
    }
    public Play play(String room) throws Exception {
        require(room.matches("[0-9]+"),"INVALID_ROOM_ID");
        JsonObject status = obj(get("https://www.douyu.com/betard/" + room),"room");
        require(num(status,"show_status") == 1 && num(status,"videoLoop") != 1, "房间未开播");
        String challenge = str(obj(get("https://www.douyu.com/swf_api/homeH5Enc?rids=" + room),"data"),"room" + room);
        String args = PlatformSigner.douyu(challenge,room,"10000000000000000000000000001501",System.currentTimeMillis()/1000);
        JsonObject response = post("https://www.douyu.com/lapi/live/getH5Play/" + room,
                args + "&cdn=&rate=-1&ver=Douyu_223061205&iar=1&ive=1&hevc=0&fa=0",headers());
        require(num(response,"error") == 0,"DOUYU_PLAY_" + str(response,"error"));
        JsonObject data = obj(response,"data");
        List<Stream> out = new ArrayList<>();
        String path = str(data,"rtmp_live").replace("&amp;","&");
        if (!path.isEmpty()) out.add(new Stream(str(data,"rtmp_url") + "/" + path,"默认"));
        return playable(out,headers());
    }
}
