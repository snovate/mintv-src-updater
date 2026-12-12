package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

class KugouLiveProvider extends PureSupport {
    private static final String API = "https://fx1.service.kugou.com";
    public String id() { return "kugoulive"; }
    public String name() { return "酷狗直播"; }
    protected Map<String,String> headers() { return Map.of("User-Agent", UA, "Referer", "https://fanxing.kugou.com/"); }
    protected List<Category> fetchCategories() throws Exception {
        var document = org.jsoup.Jsoup.parse(read("https://fanxing.kugou.com/"));
        Map<String,Category> result = new LinkedHashMap<>();
        result.put("8000", new Category("8000", "推荐"));
        for (var link : document.select("a[href*=/pcindex/category/][title]")) {
            var match = java.util.regex.Pattern.compile("/pcindex/category/(\\d{1,8})").matcher(link.attr("href"));
            if (match.find() && !Set.of("3001","3009","3014","3015").contains(match.group(1)))
                result.put(match.group(1), new Category(match.group(1), link.attr("title")));
        }
        return List.copyOf(result.values());
    }
    public Page rooms(String category, int page) throws Exception {
        page(page);
        String cid = category.isEmpty() ? "8000" : category;
        require(cid.matches("\\d{1,8}"), "INVALID_CATEGORY");
        Map<String,String> query = new LinkedHashMap<>(Map.of("pid","0","kugouId","0","doubleLiveFirst","1",
                "sysVersion","0","platform","7","device","PureLive-Web","channel","0","version","99999",
                "longitude","0","latitude","0"));
        query.putAll(Map.of("appid","1010","liveTypeFilter","0","isNew","0","entranceType","0",
                "uiMode","0","page",Integer.toString(page)));
        if (!cid.equals("8000")) query.put("cid", cid);
        JsonObject root = get(url(API + "/mfanxing-home/h5/cdn/room/index/"
                + (cid.equals("8000") ? "list" : "list_v4"), query));
        require(root.has("code") && num(root,"code") == 0, "KUGOU_DIRECTORY_RESPONSE");
        JsonObject data = obj(root,"data");
        require(data.has("list") && data.has("hasNextPage"), "KUGOU_DIRECTORY_SCHEMA");
        List<Room> result = new ArrayList<>();
        for (JsonElement element : arr(data,"list")) {
            JsonObject row = element.getAsJsonObject();
            if (str(row,"uiType").equals("star")) row = obj(row,"data");
            String room = str(row,"roomId");
            String state = row.has("liveStatus") ? str(row,"liveStatus") : row.has("status") ? str(row,"status") : str(row,"liveType");
            if (!room.matches("[1-9][0-9]{0,31}") || state.equals("0") || state.equals("-1")) continue;
            result.add(new Room(id(),room,str(row,"nickName"),image(str(row,"imgPath")),str(row,"nickName")));
        }
        return new Page(List.copyOf(result), truth(data,"hasNextPage"));
    }
    public Play play(String room) throws Exception {
        number(room);
        JsonObject root = get(url("https://service2.fanxing.kugou.com/roomcen/room/web/cdn/getEnterRoomInfo", Map.of("roomId",room)));
        JsonObject detail = obj(root,"data");
        require(root.has("code") && num(root,"code") == 0 && !obj(detail,"normalRoomInfo").isEmpty()
                && num(detail,"liveType") != -1 && !str(detail,"liveSessionId").isEmpty(), "KUGOU_NOT_LIVE");
        JsonObject media = get(url(API + "/video/pc/live/pull/mutiline/streamaddr", Map.of("std_rid",room,
                "std_plat","7","std_kid","0","streamType","1-2-4-5-8","ua","fx-flash","targetLiveTypes","1-5-6",
                "version","1000","supportEncryptMode","1","appid","1010","_",Long.toString(System.currentTimeMillis()))));
        JsonObject data = obj(media,"data");
        require(media.has("code") && num(media,"code") == 0 && str(data,"roomId").equals(room)
                && num(data,"status") == 1, "KUGOU_MEDIA_IDENTITY");
        List<Stream> streams = new ArrayList<>();
        for (JsonElement line : arr(data,"lines")) for (JsonElement profile : arr(line.getAsJsonObject(),"streamProfiles")) {
            JsonObject row = profile.getAsJsonObject();
            for (String type : List.of("httpsHls","httpsFlv")) for (JsonElement raw : arr(row,type)) {
                String address = raw.getAsString();
                okhttp3.HttpUrl parsed = okhttp3.HttpUrl.parse(address);
                if (parsed != null && parsed.isHttps() && host(address,"liveplay.live.kugou.com")
                        && Optional.ofNullable(parsed.queryParameter("token")).orElse("").startsWith("0-" + room + "-")
                        && parsed.queryParameter("txSecret") != null && parsed.queryParameter("txTime") != null)
                    streams.add(new Stream(address, type + " " + str(row,"rate")));
            }
        }
        return playable(streams,headers());
    }
}
