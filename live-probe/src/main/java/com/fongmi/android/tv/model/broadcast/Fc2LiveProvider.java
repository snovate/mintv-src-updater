package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

class Fc2LiveProvider extends PureSupport {
    private static final String ORIGIN="https://live.fc2.com";
    public String id() { return "fc2live"; }
    public String name() { return "FC2 Live"; }
    protected Map<String,String> headers() { return Map.of("User-Agent",UA,"Referer",ORIGIN+"/","Origin",ORIGIN); }
    private volatile JsonObject snapshot;
    private synchronized JsonObject directory(boolean refresh) throws Exception {
        if(refresh || snapshot==null) {
            JsonObject root=form(ORIGIN+"/contents/allchannellist.php",Map.of());
            require(root.has("time") && root.has("channel") && root.get("channel").isJsonArray(),"FC2_DIRECTORY_SCHEMA");
            snapshot=root;
        }
        return snapshot;
    }
    protected List<Category> fetchCategories() throws Exception {
        LinkedHashMap<String,Category> result=new LinkedHashMap<>();
        result.put("",new Category("","公开直播"));
        for(JsonElement raw:arr(directory(true),"channel")) {
            JsonObject row=raw.getAsJsonObject();
            if(num(row,"type")!=1) continue;
            String category=str(row,"category");
            result.put(category,new Category(category,switch(category) {
                case "1"->"聊天";case "2","3"->"游戏 / 工作";case "4"->"视频";case "9"->"音频";default->"其他";
            }));
        }
        return List.copyOf(result.values());
    }
    public Page rooms(String category,int page) throws Exception {
        page(page);
        require(category.isEmpty() || category.matches("[0-9]{1,2}"),"INVALID_CATEGORY");
        List<Room> rooms=new ArrayList<>();
        for(JsonElement raw:arr(directory(page==1),"channel")) {
            JsonObject row=raw.getAsJsonObject();
            if(num(row,"type")!=1 || num(row,"pay")!=0 || num(row,"tid")!=0 || num(row,"login")!=0
                    || (!category.isEmpty()&&!str(row,"category").equals(category))) continue;
            rooms.add(new Room(id(),requiredText(row,"id"),str(row,"title"),str(row,"image"),str(row,"name")));
        }
        int start=Math.min(rooms.size(),(page-1)*30),end=Math.min(rooms.size(),start+30);
        return new Page(List.copyOf(rooms.subList(start,end)),end<rooms.size());
    }
    public Play play(String room) throws Exception {
        number(room);
        JsonObject root=form(ORIGIN+"/api/memberApi.php",Map.of("channel","1","profile","1","user","1","streamid",room));
        JsonObject channel=obj(obj(root,"data"),"channel_data");
        require(num(root,"status")==1 && str(channel,"channelid").equals(room),"FC2_ROOM_IDENTITY");
        require(num(channel,"is_publish")==1 && num(channel,"is_limited")==0 && num(channel,"fee")==0
                && num(channel,"ticketid")==0 && num(channel,"ticket_only")==0 && num(channel,"login_only")==0,"FC2_NOT_PUBLIC_LIVE");
        if(truth(channel,"adult")) require(LivePlatformEnvironment.adultUnlocked(),"ADULT_ACCESS_REQUIRED");
        JsonObject grant=form(ORIGIN+"/api/getControlServer.php",Map.of("channel_id",room,"mode","play","orz","",
                "channel_version",requiredText(channel,"version"),"client_version","2.1.0\n [1]","client_type","pc",
                "client_app","browser_hls","ipv6",""));
        String socket=requiredText(grant,"url"),orz=requiredText(grant,"orz_raw");
        java.net.URI endpoint=java.net.URI.create(socket);
        require(grant.has("status") && num(grant,"status")==0 && endpoint.getScheme().equals("wss")
                && endpoint.getHost()!=null && (endpoint.getHost().equals("live.fc2.com") || endpoint.getHost().endsWith(".live.fc2.com"))
                && endpoint.getPath().equals("/control/channels/"+room) && endpoint.getRawQuery()==null
                && endpoint.getRawUserInfo()==null && orz.matches("[A-Za-z0-9._~-]+"),"FC2_CONTROL_GRANT");
        socket=socket+"?"+encode(Map.of("control_token",requiredText(grant,"control_token")));
        LiveMediaLease lease=new LiveMediaLease(id()+"/"+room,headers());
        try {
            JsonObject response=lease.openSocket(socket,Map.of("User-Agent",UA,"Origin",ORIGIN,"Cookie","l_ortkn="+orz),false);
            JsonObject args=obj(response,"arguments");
            require(args.has("status") && num(args,"status")==0,"FC2_HLS_ACCESS");
            String master="";
            for(JsonElement raw:arr(args,"playlists")) {
                JsonObject row=raw.getAsJsonObject();
                if(num(row,"mode")!=0 || num(row,"status")!=0) continue;
                String address=str(row,"url");
                okhttp3.HttpUrl parsed=okhttp3.HttpUrl.parse(address);
                if(parsed!=null && parsed.isHttps() && host(address,"live.fc2.com")
                        && parsed.encodedPath().equals("/a/stream/"+room+"/0/master_playlist")) {master=address;break;}
            }
            require(!master.isEmpty(),"FC2_MEDIA_IDENTITY");
            lease.cookie("l_ortkn="+orz);
            return playable(List.of(new Stream(lease.relay(master),"HLS")),headers());
        } catch(Exception error) {lease.close();throw error;}
    }
}
