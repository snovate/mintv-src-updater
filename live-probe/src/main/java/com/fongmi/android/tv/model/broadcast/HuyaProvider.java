package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import java.util.regex.*;
import java.nio.charset.StandardCharsets;
import okhttp3.HttpUrl;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

final class HuyaProvider extends PlatformSupport {
    private static final String HY_UA = "HYSDK(Windows, 30000002)_APP(pc_exe&7060000&official)_SDK(trans&2.32.3.5646)";
    public String id() { return "huya"; }
    public String name() { return "虎牙"; }
    protected Map<String, String> headers() { return Map.of("User-Agent",UA,"Referer","https://www.huya.com/"); }
    protected List<Category> fetchCategories() throws Exception {
        List<Category> out = new ArrayList<>();
        for (var parent : Map.of("1","网游","2","单机","8","娱乐","3","手游").entrySet()) {
            JsonObject response = get("https://live.cdn.huya.com/liveconfig/game/bussLive?bussType=" + parent.getKey());
            for (JsonElement e : arr(response,"data")) {
                JsonObject c = e.getAsJsonObject();
                JsonElement gid = c.get("gid");
                String ids = gid == null ? "" : gid.isJsonObject() ? str(gid.getAsJsonObject(),"value") : gid.getAsString();
                for (String game : ids.split(",")) if (game.matches("[0-9]+"))
                    out.add(new Category(game,parent.getValue() + "/" + str(c,"gameFullName")));
            }
        }
        return out;
    }
    public Page rooms(String category, int page) throws Exception {
        String endpoint = "https://www.huya.com/cache.php?m=LiveList&do=getLiveListByPage&tagAll=0&page=" + page;
        if (!category.isEmpty()) endpoint += "&gameId=" + category;
        JsonObject response = get(endpoint);
        require(!response.has("status") || num(response,"status") == 200, "HUYA_LIST_ERROR");
        JsonObject data = obj(response,"data");
        List<Room> out = new ArrayList<>();
        for (JsonElement e : arr(data,"datas")) {
            JsonObject r = e.getAsJsonObject();
            String title = str(r,"introduction"); if (title.isEmpty()) title = str(r,"roomName");
            out.add(new Room(id(),str(r,"profileRoom"),title,str(r,"screenshot"),str(r,"nick")));
        }
        return new Page(out,num(data,"page") < num(data,"totalPage"));
    }
    public Play play(String room) throws Exception {
        require(room.matches("[a-zA-Z0-9_]+"), "INVALID_ROOM_ID");
        String html = text("https://m.huya.com/" + room,Map.of("User-Agent",
                "Mozilla/5.0 (Linux; Android 10) AppleWebKit/537.36 Chrome/126.0 Mobile Safari/537.36",
                "Referer","https://m.huya.com/"));
        JsonObject root = JsonParser.parseString(objectAfter(html,"HNF_GLOBAL_INIT")).getAsJsonObject();
        JsonObject info = obj(root,"roomInfo");
        require(num(info,"eLiveStatus") == 2,"房间未开播");
        JsonObject live = obj(info,"tLiveInfo");
        JsonObject stream = obj(live,"tLiveStreamInfo");
        long uid = 0;
        Matcher id = Pattern.compile("\"lChannelId\"\\s*:\\s*(\\d+)").matcher(html);
        if (id.find()) uid = Long.parseLong(id.group(1));
        if (root.has("topSid")) try { uid = root.get("topSid").getAsLong(); } catch (RuntimeException ignored) {}
        List<Stream> output = new ArrayList<>();
        for (JsonElement e : arr(obj(stream,"vStreamInfo"),"value")) {
            JsonObject line = e.getAsJsonObject();
            String name = str(line,"sStreamName"), base = str(line,"sFlvUrl");
            if (name.isEmpty() || base.isEmpty()) continue;
            // Page tokens are fresh per playback resolution. Never cache signed URLs on disk.
            String rawToken;
            try { rawToken = HuyaToken.fetch(name); }
            catch (Exception failure) {
                BroadcastTrace.log("huya","page_token",room,BroadcastTrace.now(),0,failure.getClass().getSimpleName());
                rawToken = str(line,"sFlvAntiCode");
            }
            String token = antiCode(name,uid,rawToken);
            output.add(new Stream(base + "/" + name + ".flv?" + token + "&codec=264",str(line,"sCdnType")));
        }
        return playable(output,Map.of("User-Agent",HY_UA,"Referer","https://www.huya.com/"));
    }
    static String antiCode(String stream, long uid, String token) throws Exception {
        HttpUrl parsed = HttpUrl.parse("https://token.invalid/?" + token);
        require(parsed != null,"HUYA_TOKEN");
        String fm = parsed.queryParameter("fm");
        if (fm == null) return token;
        String ctype = parsed.queryParameter("ctype"), time = parsed.queryParameter("wsTime"), platform = parsed.queryParameter("t");
        if (ctype == null) ctype = "huya_pc_exe";
        if (platform == null) platform = "0";
        require(time != null,"HUYA_TOKEN_TIME");
        long sequence = uid + System.currentTimeMillis();
        long low = uid & 0xffffffffL;
        long rotated = (uid & 0xffffffff00000000L) | ((low << 8 | low >>> 24) & 0xffffffffL);
        String prefix = new String(Base64.getDecoder().decode(fm),StandardCharsets.UTF_8).split("_",2)[0];
        long actualUid = platform.equals("103") ? uid : rotated;
        String secret = md5(prefix + "_" + actualUid + "_" + stream + "_" + md5(sequence + "|" + ctype + "|" + platform) + "_" + time);
        Map<String,String> query = new LinkedHashMap<>();
        query.put("wsSecret",secret); query.put("wsTime",time); query.put("seqid",String.valueOf(sequence));
        query.put("ctype",ctype); query.put("ver","1"); query.put("fs",Objects.requireNonNullElse(parsed.queryParameter("fs"),""));
        query.put("fm",fm); query.put("t",platform);
        if (platform.equals("103")) { query.put("uid",String.valueOf(uid)); query.put("uuid",String.valueOf(System.nanoTime() & 0xffffffffL)); }
        else query.put("u",String.valueOf(rotated));
        return Objects.requireNonNull(HttpUrl.parse(url("https://token.invalid/",query))).encodedQuery();
    }
}
