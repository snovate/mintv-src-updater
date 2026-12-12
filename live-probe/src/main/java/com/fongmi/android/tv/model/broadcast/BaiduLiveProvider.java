package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

class BaiduLiveProvider extends PureSupport {
    private record Cursor(String session, int refresh) {}
    private final Map<String,Map<Integer,Cursor>> cursors = new HashMap<>();
    private final String device = "pc-" + UUID.randomUUID().toString().replace("-","");
    public String id() { return "baidulive"; }
    public String name() { return "百度直播"; }
    protected Map<String,String> headers() { return Map.of("User-Agent",UA,"Origin","https://live.baidu.com","Referer","https://live.baidu.com/"); }
    protected List<Category> fetchCategories() throws Exception {
        JsonObject tab = obj(feed("rec:570",1,new Cursor("",1)),"tab");
        require(num(tab,"inner_errno")==0 && tab.has("items"),"BAIDU_CATEGORY_SCHEMA");
        List<Category> result = new ArrayList<>();
        for(JsonElement value:arr(tab,"items")) {
            JsonObject row=value.getAsJsonObject();
            result.add(new Category(requiredText(row,"type")+":"+requiredText(row,"channel_id"),requiredText(row,"name")));
        }
        return List.copyOf(result);
    }
    static String sign(Map<String,String> parameters) {
        TreeMap<String,String> sorted=new TreeMap<>(parameters);
        sorted.remove("sign");
        return md5(sorted.entrySet().stream().map(e->e.getKey()+"="+e.getValue())
                .collect(java.util.stream.Collectors.joining("&"))+"&CtmXzYPtdE58nCCcvqM0ectyqW3N5rfY");
    }
    private JsonObject feed(String category,int page,Cursor cursor) throws Exception {
        String[] parts=category.split(":");
        require(parts.length==2 && parts[0].matches("[a-z][a-z0-9_]{0,31}") && parts[1].matches("[1-9][0-9]{0,5}"),"INVALID_CATEGORY");
        Map<String,String> fields=new LinkedHashMap<>();
        fields.putAll(Map.of("appname","pclive","sid","","ua","320_480_pc_1.0_0","uid",device,
                "timestamp",Long.toString(System.currentTimeMillis()/1000),"source","pclive",
                "resource",page==1?"banner,tab,feed":"feed","scene","pc_channel","session_id",cursor.session()));
        fields.putAll(Map.of("refresh_type",page==1?"0":"1","refresh_index",Integer.toString(cursor.refresh()),
                "tab",parts[0],"channel_id",parts[1]));
        fields.put("sign",sign(fields));
        JsonObject root=form("https://tiebac.baidu.com/livefeed/feed",fields);
        require(root.has("errno") && num(root,"errno")==0 && obj(root,"data").has("feed"),"BAIDU_DIRECTORY_RESPONSE");
        return obj(root,"data");
    }
    public synchronized Page rooms(String category,int page) throws Exception {
        page(page);
        String key=category.isEmpty()?"rec:570":category;
        Map<Integer,Cursor> state=cursors.computeIfAbsent(key,k->new HashMap<>());
        if(page==1) state.clear();
        for(int next=1;next<page;next++) if(!state.containsKey(next+1)) {
            Page previous=load(key,next,state);
            if(!previous.more()) return new Page(List.of(),false);
        }
        return load(key,page,state);
    }
    private Page load(String category,int page,Map<Integer,Cursor> state) throws Exception {
        Cursor cursor=page==1?new Cursor("",1):state.get(page);
        require(cursor!=null,"BAIDU_CURSOR_MISSING");
        JsonObject feed=obj(feed(category,page,cursor),"feed");
        require(feed.has("inner_errno") && num(feed,"inner_errno")==0 && feed.has("items"),"BAIDU_FEED_SCHEMA");
        String session=requiredText(feed,"session_id");
        require(feed.has("refresh_index"),"BAIDU_CURSOR_SCHEMA");
        state.put(page+1,new Cursor(session,num(feed,"refresh_index")+1));
        List<Room> result=new ArrayList<>();
        JsonArray rows=arr(feed,"items");
        for(JsonElement value:rows) {
            JsonObject row=value.getAsJsonObject();
            String room=str(row,"room_id");
            if(num(row,"live_status")!=1 || !room.matches("[1-9][0-9]{0,31}")) continue;
            result.add(new Room(id(),room,str(row,"title"),str(row,"cover"),str(obj(row,"host"),"name")));
        }
        return new Page(List.copyOf(result),rows.size()>=10);
    }
    public Play play(String room) throws Exception {
        number(room);
        JsonObject payload=jsonObject(Map.of("data",Map.of("room_id",room,"device_id",device,"source_type",0),
                "replay_slice",0,"nid","","schemeParams",Map.of("src_pre","pc","src_suf","other","shareTaskInfo",
                        jsonObject(Map.of("room_id",room)).toString())));
        JsonObject root=get(url("https://mbd.baidu.com/searchbox",Map.of("cmd","371","action","star","service","bdbox",
                "osname","pc","data",payload.toString(),"ua","360_740_ANDROID_0","bd_vid","","uid",device,
                "_",Long.toString(System.currentTimeMillis()))));
        JsonObject data=obj(obj(root,"data"),"371");
        require(root.has("errno") && num(root,"errno")==0 && data.has("error_code") && num(data,"error_code")==0
                && data.has("status") && num(data,"status")==0 && num(data,"is_forbidden_url")==0
                && num(data,"ban_status")==0 && num(data,"has_pay_service")==0,"BAIDU_NOT_PUBLIC_LIVE");
        JsonObject video=obj(data,"video");
        List<Stream> streams=new ArrayList<>();
        for(JsonElement value:arr(video,"url_clarity_list")) {
            JsonObject row=value.getAsJsonObject();
            add(streams,obj(row,"urls"),room,str(row,"resolution"));
        }
        for(JsonElement value:arr(video,"url_list")) {
            JsonObject row=value.getAsJsonObject();
            for(JsonElement urls:arr(row,"urls")) add(streams,urls.getAsJsonObject(),room,str(row,"resolution"));
        }
        for(String key:List.of("live_hls_url","live_flv_url","live_flv_url_origin","hevc_url"))
            media(streams,str(video,key),room,key);
        return playable(streams,headers());
    }
    private void add(List<Stream> streams,JsonObject urls,String room,String quality) {
        for(String key:List.of("avc_flv","flv","hls","hevc_flv")) media(streams,str(urls,key),room,quality+" "+key);
    }
    private void media(List<Stream> streams,String address,String room,String quality) {
        okhttp3.HttpUrl parsed=okhttp3.HttpUrl.parse(address);
        if(parsed==null || !(host(address,"hls-live.bdstatic.com") || host(address,"flv-live.bdstatic.com")
                || host(address,"liveshow.bdstatic.com"))) return;
        if(!parsed.encodedPath().startsWith("/live/") || !java.util.regex.Pattern.compile("(?:^|_)"
                +java.util.regex.Pattern.quote(room)+"(?:[-./]|$)").matcher(parsed.encodedPath()).find()) return;
        if(parsed.host().equals("flv-live.bdstatic.com")) address=parsed.newBuilder().scheme("http").port(80).build().toString();
        streams.add(new Stream(address,quality));
    }
}
