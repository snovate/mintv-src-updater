package com.fongmi.android.tv.model.broadcast;

import com.google.gson.*;
import java.util.*;
import okhttp3.HttpUrl;
import static com.fongmi.android.tv.model.broadcast.BroadcastHttp.*;

final class DouyinProvider extends PlatformSupport {
    private static final String DY_UA="Mozilla/5.0 (Windows NT 10.0; WOW64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/116.0.5845.97 Safari/537.36 Core/1.116.567.400 QQBrowser/19.7.6764.400";
    public String id(){return "douyin";}
    public String name(){return "抖音";}
    @Override protected void refreshTransientState(){/* CookieJar/MS token are refreshed on each page request. */}
    protected Map<String,String> headers(){return Map.of("User-Agent",DY_UA,"Referer","https://live.douyin.com/");}
    protected List<Category> fetchCategories() throws Exception {
        String page=text("https://live.douyin.com/",headers());
        List<Category> out=new ArrayList<>();
        int from=0;
        while((from=page.indexOf("categoryData",from))>=0){
            int brace=page.indexOf('{',from),depth=0;char quote=0;boolean escape=false;int end=-1;
            for(int i=brace;brace>=0&&i<page.length();i++){
                char c=page.charAt(i);
                if(escape){escape=false;continue;}
                if(quote!=0){if(c=='\\')escape=true;else if(c==quote)quote=0;continue;}
                if(c=='"'){quote=c;continue;}
                if(c=='{')depth++;
                else if(c=='}'&&--depth==0){end=i+1;break;}
            }
            if(end>brace)try{collectCategories(JsonParser.parseString(page.substring(brace,end)),out);}
            catch(RuntimeException ignored){}
            from+=12;
        }
        require(!out.isEmpty(),"DOUYIN_CATEGORY_SCHEMA");
        return out;
    }
    private static void collectCategories(JsonElement element,List<Category> out){
        if(element.isJsonObject()){
            JsonObject value=element.getAsJsonObject(),partition=obj(value,"partition");
            if(partition.has("id_str") && partition.has("type"))out.add(new Category(str(partition,"id_str")+","+str(partition,"type"),str(partition,"title")));
            for(var e:value.entrySet())if(e.getValue().isJsonArray()||e.getValue().isJsonObject())collectCategories(e.getValue(),out);
        }else if(element.isJsonArray())for(JsonElement child:element.getAsJsonArray())collectCategories(child,out);
    }
    private LinkedHashMap<String,String> params(){
        LinkedHashMap<String,String> p=new LinkedHashMap<>();
        p.put("aid","6383");p.put("app_name","douyin_web");p.put("live_id","1");p.put("device_platform","web");
        p.put("language","zh-CN");p.put("browser_language","zh-CN");p.put("browser_platform","Win32");p.put("browser_name","Chrome");p.put("browser_version","116.0.0.0");
        return p;
    }
    private JsonObject signed(String endpoint,Map<String,String> p)throws Exception{
        HttpUrl u=Objects.requireNonNull(HttpUrl.parse(url(endpoint,p)));
        return get(u.newBuilder().addQueryParameter("a_bogus",DouyinSignature.sign(u.encodedQuery(),DY_UA)).build().toString());
    }
    public Page rooms(String category,int page)throws Exception{
        JsonObject profile=json("https://live.douyin.com/webcast/user/me/",headers());
        String msToken=str(obj(profile,"data"),"msToken");
        if(msToken.isEmpty())msToken=str(profile,"msToken");
        String[] ids=(category.isEmpty()?"720,1":category).split(",");
        Map<String,String> p=params();
        p.put("enter_from","link_share");p.put("cookie_enabled","true");p.put("screen_width","1980");p.put("screen_height","1080");
        p.put("browser_name","Edge");p.put("browser_online","true");p.put("count","15");p.put("offset",String.valueOf((page-1)*15));
        if(!msToken.isEmpty())p.put("msToken",msToken);
        p.put("partition",ids[0]);p.put("partition_type",ids[1]);p.put("req_from","2");
        JsonObject response=signed("https://live.douyin.com/webcast/web/partition/detail/room/v2/",p);
        require(num(response,"status_code")==0,"DOUYIN_LIST_ERROR");
        JsonArray list=arr(obj(response,"data"),"data");List<Room> out=new ArrayList<>();
        for(JsonElement e:list){JsonObject row=e.getAsJsonObject(),room=obj(row,"room");
            out.add(new Room(id(),str(row,"web_rid"),str(room,"title"),firstUrl(obj(room,"cover")),str(obj(room,"owner"),"nickname")));}
        return new Page(out,list.size()>=15);
    }
    public Play play(String room)throws Exception{
        require(room.matches("[a-zA-Z0-9_]+"),"INVALID_ROOM_ID");
        text("https://live.douyin.com/"+room,headers());
        JsonObject profile=json("https://live.douyin.com/webcast/user/me/",headers());
        String msToken=str(obj(profile,"data"),"msToken");
        if(msToken.isEmpty())msToken=str(profile,"msToken");
        Map<String,String> p=params();p.put("web_rid",room);p.put("msToken",msToken);
        JsonObject response=signed("https://live.douyin.com/webcast/room/web/enter/",p);
        JsonArray data=arr(obj(response,"data"),"data");
        require(!data.isEmpty(),"DOUYIN_ROOM_UNAVAILABLE");
        JsonObject detail=data.get(0).getAsJsonObject();require(num(detail,"status")==2,"房间未开播");
        JsonObject stream=obj(detail,"stream_url"),pull=obj(obj(stream,"live_core_sdk_data"),"pull_data");
        List<Stream> out=new ArrayList<>();String encoded=str(pull,"stream_data");
        if(encoded.startsWith("{")){
            JsonObject levels=obj(JsonParser.parseString(encoded).getAsJsonObject(),"data");
            for(String quality:List.of("origin","uhd","hd","sd","ld")){
                JsonObject main=obj(obj(levels,quality),"main");
                for(String format:List.of("flv","hls"))if(!str(main,format).isEmpty())out.add(new Stream(str(main,format),quality));
            }
        }
        for(String key:List.of("flv_pull_url","hls_pull_url_map"))for(var entry:obj(stream,key).entrySet())
            if(entry.getValue().isJsonPrimitive())out.add(new Stream(entry.getValue().getAsString(),entry.getKey()));
        if(!str(stream,"hls_pull_url").isEmpty())out.add(new Stream(str(stream,"hls_pull_url"),"默认"));
        return playable(out,headers());
    }
}
