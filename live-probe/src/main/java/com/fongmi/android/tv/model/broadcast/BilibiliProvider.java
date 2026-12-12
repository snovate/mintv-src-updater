package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

final class BilibiliProvider extends PlatformSupport {
    private volatile String mixin = "";
    private long keyTime;
    private static final int[] MIX = {46,47,18,2,53,8,23,32,15,50,10,31,58,3,45,35,27,43,5,49,33,9,42,19,29,28,14,39,12,38,41,13,37,48,7,16,24,55,40,61,26,17,0,1,60,51,30,4,22,25,54,21,56,59,6,63,57,62,11,36,20,34,44,52};
    public String id() { return "bilibili"; }
    public String name() { return "哔哩哔哩"; }
    @Override protected synchronized void refreshTransientState(){mixin="";keyTime=0;}
    protected Map<String, String> headers() { return Map.of("User-Agent", UA, "Referer", "https://live.bilibili.com/"); }
    protected List<Category> fetchCategories() throws Exception {
        List<Category> output = new ArrayList<>();
        for (JsonElement parent : arr(get("https://api.live.bilibili.com/room/v1/Area/getList?need_entrance=1&parent_id=0"), "data")) {
            JsonObject p = parent.getAsJsonObject();
            for (JsonElement child : arr(p, "list")) {
                JsonObject c = child.getAsJsonObject();
                output.add(new Category(str(p,"id") + "/" + str(c,"id"), str(p,"name") + "/" + str(c,"name")));
            }
        }
        return output;
    }
    private synchronized String signed(String endpoint, Map<String, String> params) throws Exception {
        if (mixin.isEmpty() || System.currentTimeMillis() - keyTime > 3600000) {
            JsonObject keys = obj(obj(get("https://api.bilibili.com/x/web-interface/nav"),"data"),"wbi_img");
            String raw = fileKey(str(keys,"img_url")) + fileKey(str(keys,"sub_url"));
            require(raw.length() == 64, "BILIBILI_WBI_KEY");
            StringBuilder mixed = new StringBuilder();
            for (int i = 0; i < 32; i++) mixed.append(raw.charAt(MIX[i]));
            mixin = mixed.toString(); keyTime = System.currentTimeMillis();
        }
        SortedMap<String, String> sorted = new TreeMap<>(params);
        sorted.put("wts", String.valueOf(System.currentTimeMillis() / 1000));
        StringJoiner query = new StringJoiner("&");
        sorted.forEach((key, value) -> query.add(encode(key) + "=" + encode(value.replaceAll("[!'()*]", ""))));
        return endpoint + "?" + query + "&w_rid=" + md5(query + mixin);
    }
    private static String fileKey(String url) {
        int begin = url.lastIndexOf('/') + 1, end = url.lastIndexOf('.');
        return end > begin ? url.substring(begin, end) : "";
    }
    private static String encode(String value) { return URLEncoder.encode(value, StandardCharsets.UTF_8).replace("+", "%20").replace("*", "%2A").replace("%7E", "~"); }
    public Page rooms(String category, int page) throws Exception {
        return rooms(category,page,false);
    }
    private Page rooms(String category,int page,boolean retried)throws Exception{
        Map<String, String> params = new LinkedHashMap<>();
        params.put("platform","web"); params.put("page",String.valueOf(page));
        String endpoint;
        if (category.isEmpty()) {
            endpoint = "https://api.live.bilibili.com/xlive/web-interface/v1/second/getListByArea";
            params.put("sort","online"); params.put("page_size","30");
        } else {
            String[] ids = category.split("/");
            endpoint = "https://api.live.bilibili.com/xlive/web-interface/v1/second/getList";
            params.put("parent_area_id",ids[0]); params.put("area_id",ids[1]); params.put("sort_type","online");
        }
        JsonObject response = get(signed(endpoint, params));
        if (num(response,"code") == -403&&!retried) { mixin = ""; return rooms(category,page,true); }
        require(num(response,"code") == 0, "BILIBILI_" + num(response,"code"));
        JsonObject data = obj(response,"data");
        List<Room> output = new ArrayList<>();
        for (JsonElement element : arr(data,"list")) {
            JsonObject row = element.getAsJsonObject();
            output.add(new Room(id(), str(row,"roomid"), str(row,"title"), str(row,"cover"), str(row,"uname")));
        }
        return new Page(output, num(data,"has_more") == 1);
    }
    public Play play(String room) throws Exception {
        JsonObject status = obj(get("https://api.live.bilibili.com/room/v1/Room/get_info?room_id=" + room),"data");
        require(num(status,"live_status") == 1, "房间未开播");
        JsonObject response = get("https://api.live.bilibili.com/xlive/web-room/v2/index/getRoomPlayInfo?room_id="
                + room + "&protocol=0,1&format=0,2&codec=0&platform=web&qn=10000");
        JsonObject play = obj(obj(obj(response,"data"),"playurl_info"),"playurl");
        List<Stream> output = new ArrayList<>();
        for (JsonElement stream : arr(play,"stream"))
            for (JsonElement format : arr(stream.getAsJsonObject(),"format"))
                for (JsonElement codec : arr(format.getAsJsonObject(),"codec")) {
                    JsonObject c = codec.getAsJsonObject();
                    for (JsonElement host : arr(c,"url_info")) {
                        JsonObject h = host.getAsJsonObject();
                        output.add(new Stream(str(h,"host") + str(c,"base_url") + str(h,"extra"), "清晰度" + str(c,"current_qn")));
                    }
                }
        output.sort(Comparator.comparingInt(s -> s.url().contains("mcdn") ? 1 : 0));
        return playable(output, headers());
    }
}
