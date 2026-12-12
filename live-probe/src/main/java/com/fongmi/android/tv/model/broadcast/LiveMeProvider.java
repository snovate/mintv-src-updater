package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

class LiveMeProvider extends PureSupport {
    private static final String API="https://live.liveme.com";
    private final java.util.concurrent.atomic.AtomicInteger counter=new java.util.concurrent.atomic.AtomicInteger();
    public String id() { return "liveme"; }
    public String name() { return "LiveMe"; }
    protected Map<String,String> headers() { return Map.of("User-Agent",UA,"Referer","https://www.liveme.com/","Origin","https://www.liveme.com"); }
    protected List<Category> fetchCategories() { return List.of(new Category("featured","热门")); }
    private Map<String,String> guest() {
        return Map.of("alias","liveme","tongdun_black_box","1","os","web","_time",
                Long.toString(System.currentTimeMillis()),"h5","1","thirdchannel","6");
    }
    public Page rooms(String category,int page) throws Exception {
        page(page);
        require(category.isEmpty() || category.equals("featured"),"INVALID_CATEGORY");
        JsonObject root=get(url("https://lvapi.liveme.com/live/featurelist",Map.of("countryCode","GLOBAL",
                "page_index",Integer.toString(page),"page_size","20","pid","3","posid","3002","h5","1")));
        JsonObject data=obj(root,"data");
        require(data.has("video_info") && data.has("next_page"),"LIVEME_DIRECTORY_SCHEMA");
        List<Room> rooms=new ArrayList<>();
        for(JsonElement value:arr(data,"video_info")) {
            JsonObject row=value.getAsJsonObject();
            if(str(row,"ushortid").isEmpty()) continue;
            if(num(row,"online")!=1 || num(row,"status")!=0 || num(row,"roomstate")!=0) continue;
            rooms.add(new Room(id(),str(row,"ushortid"),str(row,"title"),str(row,"videocapture"),str(row,"uname")));
        }
        return new Page(List.copyOf(rooms),num(data,"next_page")==1);
    }
    static Map<String,String> signedFields(Map<String,String> body,String timestamp) {
        Map<String,String> fields=new LinkedHashMap<>(body);
        fields.putAll(Map.of("lm_s_id","LM6000101139961122666757","lm_s_ts",timestamp,
                "lm_s_str",md5(timestamp),"lm_s_ver","1","h5","1"));
        return fields;
    }
    static String signature(Map<String,String> query,Map<String,String> fields) {
        TreeMap<String,String> all=new TreeMap<>(query);all.putAll(fields);
        StringBuilder value=new StringBuilder();
        all.forEach((key,item)->value.append(key).append(item));
        return md5(value+"LM6000101139961122666757"+fields.get("lm_s_ts")+"dd46dbb442b6e4ba817d6347d2ddf493");
    }
    protected JsonObject signedRequest(String address,Map<String,String> fields,String signature) throws Exception {
        Map<String,String> signed=new HashMap<>(headers());signed.put("lm-s-sign",signature);
        return post(address,encode(fields),signed);
    }
    public Play play(String room) throws Exception {
        number(room);
        Map<String,String> mappingQuery=new HashMap<>(guest());mappingQuery.put("short_id",room);
        JsonObject mapping=obj(get(url(API+"/liveme_ent/v1/user/uid_vid_by_short_id",mappingQuery)),"data");
        String uid=requiredText(mapping,"uid"), vid=requiredText(mapping,"vid");
        Map<String,String> query=Map.of("alias","liveme","tongdun_black_box","1","os","web");
        String timestamp=System.currentTimeMillis()+Integer.toString(Math.floorMod(counter.getAndIncrement(),10000));
        String nonce=UUID.randomUUID().toString().replace("-","");
        Map<String,String> fields=signedFields(Map.of("_time",Long.toString(System.currentTimeMillis()),
                "thirdchannel","6","videoid",vid,"area","en","vali",nonce.substring(0,4)+"l"+nonce.substring(4,8)+"m"+nonce.substring(8,13)),timestamp);
        JsonObject data=obj(signedRequest(url(API+"/live/queryinfosimple",query),fields,signature(query,fields)),"data");
        JsonObject video=obj(data,"video_info"), user=obj(data,"user_info");
        require(str(video,video.has("ushortid")?"ushortid":"short_id").equals(room)
                && str(video,video.has("vid")?"vid":"vdoid").equals(vid)
                && str(video,"userid").equals(uid),"LIVEME_ROOM_IDENTITY");
        require(num(video,"online")==1 && video.has("status") && num(video,"status")==0
                && video.has("roomstate") && num(video,"roomstate")==0 && num(video,"ispvt")!=1
                && num(video,"livebptype")!=7,"LIVEME_NOT_PUBLIC_LIVE");
        String label=str(video,"hot_label_v2");
        if(video.has("hot_label_v2") && video.get("hot_label_v2").isJsonObject()) label=str(obj(video,"hot_label_v2"),"text");
        if(label.startsWith("{")) label=str(object(label),"text");
        require(!label.equalsIgnoreCase("paid broadcast"),"LIVEME_PAID");
        List<Stream> streams=new ArrayList<>();
        for(String key:List.of("videosource","videosourcemore","smallsource","smallsourcemore","hlsvideosource"))
            collect(video.get(key),key,streams,0);
        return playable(streams,headers());
    }
    private void collect(JsonElement raw,String quality,List<Stream> streams,int depth) {
        if(raw==null || raw.isJsonNull() || depth>3) return;
        if(raw.isJsonArray()) {for(JsonElement value:raw.getAsJsonArray()) collect(value,quality,streams,depth+1);return;}
        if(raw.isJsonObject()) {for(var entry:raw.getAsJsonObject().entrySet()) collect(entry.getValue(),quality,streams,depth+1);return;}
        String value=raw.getAsString().trim();
        if(value.startsWith("[") || value.startsWith("{")) {
            try{collect(JsonParser.parseString(value),quality,streams,depth+1);}catch(RuntimeException ignored){}
        } else if(host(value,"linkv.fun") || host(value,"emolm.com") || host(value,"liveme.com"))
            streams.add(new Stream(value,quality));
    }
}
