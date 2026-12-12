package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.util.*;
import javax.crypto.*;
import javax.crypto.spec.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

class LookLiveProvider extends PureSupport {
    public String id() { return "looklive"; }
    public String name() { return "LOOK直播"; }
    protected Map<String,String> headers() { return Map.of("User-Agent",UA,"Referer","https://look.163.com/","Origin","https://look.163.com"); }
    protected List<Category> fetchCategories() { return List.of(new Category("video","视频"),new Category("audio","语音")); }
    static Map<String,String> encrypted(JsonObject payload) throws Exception {
        String secret = "0123456789abcdef";
        String params = aes(aes(payload.toString(),"0CoJUm6Qyw8W8jud"),secret);
        String modulus = "00e0b509f6259df8642dbc35662901477df22677ec152b5ff68ace615bb7b725152b3ab17a876aea8a5aa76d2e417629ec"
                + "4ee341f56135fccf695280104e0312ecbda92557c93870114af6c9d05c4f7f0c3685b7a46bee255932575cce10b424d813"
                + "cfe4875d3e82047b97ddef52741d546b8e289dc6935b3ece0462db0a22b8e7";
        String key = new BigInteger(1,new StringBuilder(secret).reverse().toString().getBytes(StandardCharsets.UTF_8))
                .modPow(new BigInteger("10001",16),new BigInteger(modulus,16)).toString(16);
        return Map.of("params",params,"encSecKey","0".repeat(256-key.length())+key);
    }
    private static String aes(String text, String key) throws Exception {
        Cipher cipher = Cipher.getInstance("AES/CBC/PKCS5Padding");
        cipher.init(Cipher.ENCRYPT_MODE,new SecretKeySpec(key.getBytes(StandardCharsets.UTF_8),"AES"),
                new IvParameterSpec("0102030405060708".getBytes(StandardCharsets.UTF_8)));
        return Base64.getEncoder().encodeToString(cipher.doFinal(text.getBytes(StandardCharsets.UTF_8)));
    }
    protected JsonObject request(String path, JsonObject payload) throws Exception {
        JsonObject root = form("https://api.look.163.com"+path,encrypted(payload));
        require(num(root,"code") == 200 && root.has("data"), "LOOK_RESPONSE");
        return obj(root,"data");
    }
    public Page rooms(String category, int page) throws Exception {
        page(page);
        require(category.isEmpty() || Set.of("audio","video").contains(category), "INVALID_CATEGORY");
        boolean audio = category.equals("audio");
        JsonObject data = request(audio ? "/weapi/livestream/listen/homepage/recommend/list"
                : "/weapi/livestream/homepage/recommend",jsonObject(Map.of("offset",(page-1)*20,"limit",20)));
        require(data.has("itemList") && data.has("hasMore"), "LOOK_DIRECTORY_SCHEMA");
        List<Room> rooms = new ArrayList<>();
        for (JsonElement element : arr(data,"itemList")) {
            JsonObject row = element.getAsJsonObject(), live = obj(row,"liveData"), user = obj(live,"userInfo");
            if (num(row,"type") != 1 || num(live,"liveType") != (audio ? 2 : 1)) continue;
            String room = requiredText(user,"liveRoomNo");
            rooms.add(new Room(id(),room,str(live,"liveTitle"),image(str(live,"liveCoverUrl")),str(user,"nickname")));
        }
        return new Page(List.copyOf(rooms),truth(data,"hasMore"));
    }
    public Play play(String room) throws Exception {
        number(room);
        JsonObject data = request("/weapi/livestream/room/get/v3",jsonObject(Map.of("liveRoomNo",room)));
        require(str(obj(data,"anchor"),"liveRoomNo").equals(room), "LOOK_ROOM_IDENTITY");
        require(num(data,"liveStatus") == 1,"LOOK_NOT_LIVE");
        JsonObject media = obj(obj(data,"roomInfo"),"liveUrl");
        List<Stream> streams = new ArrayList<>();
        for (String key : List.of("hlsPullUrl","httpPullUrl")) {
            String address = str(media,key);
            if (host(address,"126.net") || host(address,"163.com"))
                streams.add(new Stream(address,key));
        }
        return playable(streams,headers());
    }
}
