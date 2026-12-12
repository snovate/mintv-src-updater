package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

class SoopProvider extends PureSupport {
    private static final String PLAYER = "https://live.sooplive.co.kr/afreeca/player_live_api.php";
    public String id() { return "soop"; }
    public String name() { return "SOOP直播"; }
    protected Map<String,String> headers() { return Map.of("User-Agent",UA,"Origin","https://www.sooplive.co.kr","Referer","https://www.sooplive.co.kr/"); }
    protected List<Category> fetchCategories() throws Exception {
        List<Category> result = new ArrayList<>();
        for (int page=1;page<=100;page++) {
            JsonObject data = obj(get(url("https://sch.sooplive.co.kr/api.php",Map.of("m","categoryList","szKeyword","",
                    "szOrder","view_cnt","nPageNo",Integer.toString(page),"nListCnt","120","nOffset","0","szPlatform","pc"))),"data");
            require(data.has("list"),"SOOP_CATEGORY_SCHEMA");
            JsonArray rows = arr(data,"list");
            for (JsonElement value:rows) {
                JsonObject row=value.getAsJsonObject();
                result.add(new Category(requiredText(row,"category_no"),requiredText(row,"category_name")));
            }
            if(rows.size()<120) break;
        }
        return List.copyOf(result);
    }
    public Page rooms(String category,int page) throws Exception {
        page(page);
        JsonArray rows;
        if(category.isEmpty()) {
            JsonObject root=get(url("https://live.sooplive.co.kr/api/main_broad_list_api.php",Map.of("selectType","action",
                    "selectValue","all","orderType","view_cnt","pageNo",Integer.toString(page),"lang","ko_KR")));
            require(root.has("broad"),"SOOP_DIRECTORY_SCHEMA");
            rows=arr(root,"broad");
        } else {
            require(category.matches("\\d{1,12}"),"INVALID_CATEGORY");
            JsonObject data=obj(get(url("https://sch.sooplive.co.kr/api.php",Map.of("m","categoryContentsList","szType","live",
                    "nPageNo",Integer.toString(page),"nListCnt","30","szPlatform","pc","szOrder","view_cnt_desc","szCateNo",category))),"data");
            require(data.has("list"),"SOOP_DIRECTORY_SCHEMA");
            rows=arr(data,"list");
        }
        List<Room> out=new ArrayList<>();
        for(JsonElement value:rows) {
            JsonObject row=value.getAsJsonObject();
            out.add(new Room(id(),requiredText(row,"user_id"),str(row,"broad_title"),
                    image(str(row,row.has("thumbnail")?"thumbnail":"broad_thumb")),str(row,"user_nick")));
        }
        return new Page(List.copyOf(out),rows.size()>=30);
    }
    protected JsonObject player(String room,String bno,String type,String quality) throws Exception {
        return obj(form(url(PLAYER,Map.of("bjid",room)),Map.ofEntries(Map.entry("bid",room),Map.entry("bno",bno),
                Map.entry("type",type),Map.entry("pwd",""),Map.entry("player_type","html5"),Map.entry("stream_type","common"),
                Map.entry("quality",quality),Map.entry("mode","landing"),Map.entry("from_api","0"),Map.entry("is_revive","false"))),"CHANNEL");
    }
    public Play play(String room) throws Exception {
        require(room.matches("[A-Za-z0-9_]{1,64}"),"INVALID_ROOM_ID");
        JsonObject channel=player(room,"","live","HD");
        require(num(channel,"RESULT")==1 && str(channel,"BJID").equals(room),"SOOP_NOT_LIVE");
        String bno=requiredText(channel,"BNO"), rmd=requiredText(channel,"RMD"), cdn=requiredText(channel,"CDN");
        require(host(rmd,"sooplive.co.kr") || host(rmd,"afreecatv.com"),"SOOP_ASSIGN_HOST");
        String type=cdn.contains("gs_cdn")?"gs_cdn_pc_web":cdn.contains("lg_cdn")?"lg_cdn_pc_web":cdn;
        List<Stream> streams=new ArrayList<>();
        for(JsonElement raw:arr(channel,"VIEWPRESET")) {
            String quality=str(raw.getAsJsonObject(),"name");
            if(quality.isEmpty()||quality.equalsIgnoreCase("auto")) continue;
            String address=str(get(url(rmd.replaceFirst("/$","")+"/broad_stream_assign.html",
                    Map.of("return_type",type,"broad_key",bno+"-common-"+quality+"-hls"))),"view_url");
            String aid=str(player(room,bno,"aid",quality),"AID");
            if(!address.isEmpty()&&!aid.isEmpty())
                streams.add(new Stream(url(address,Map.of("aid",aid)),quality));
        }
        return playable(streams,headers());
    }
}
