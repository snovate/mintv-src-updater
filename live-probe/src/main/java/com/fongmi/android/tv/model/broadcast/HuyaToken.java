package com.fongmi.android.tv.model.broadcast;

import java.io.*;
import java.nio.*;
import java.nio.charset.StandardCharsets;
import java.util.*;

/**
 * Minimal Java TARS/TUP-v3 codec for liveui.getCdnTokenInfoEx, independently
 * implemented against the public wire format; see THIRD_PARTY_NOTICES.md.
 */
final class HuyaToken {
    private HuyaToken(){}
    private static final class Writer {
        final ByteArrayOutputStream bytes=new ByteArrayOutputStream();
        void head(int type,int tag){if(tag<15)bytes.write(tag<<4|type);else{bytes.write(240|type);bytes.write(tag);}}
        void number(long value,int tag){
            if(value==0){head(12,tag);return;}
            int type=value>=Byte.MIN_VALUE&&value<=Byte.MAX_VALUE?0:value>=Short.MIN_VALUE&&value<=Short.MAX_VALUE?1:value>=Integer.MIN_VALUE&&value<=Integer.MAX_VALUE?2:3;
            head(type,tag);int size=1<<type;for(int i=size-1;i>=0;i--)bytes.write((int)(value>>>(8*i)));
        }
        void string(String value,int tag){
            byte[] text=value.getBytes(StandardCharsets.UTF_8);
            if(text.length<=255){head(6,tag);bytes.write(text.length);}else{head(7,tag);for(int i=3;i>=0;i--)bytes.write(text.length>>>(i*8));}
            bytes.writeBytes(text);
        }
        void binary(byte[] value,int tag){head(13,tag);head(0,0);number(value.length,0);bytes.writeBytes(value);}
        void map(Map<String,byte[]> values,int tag){
            head(8,tag);number(values.size(),0);
            values.forEach((key,value)->{string(key,0);binary(value,1);});
        }
    }
    static String fetch(String stream)throws Exception{
        Writer request=new Writer();request.head(10,0);
        request.string("",0);request.string(stream,1);request.number(0,2);
        request.head(10,3);request.number(0,0);request.string("",1);request.string("",2);
        request.string("pc_exe&7060000&official",3);request.string("",4);request.number(0,5);request.string("",6);request.string("",7);request.head(11,0);
        request.head(10,4);request.number(66,0);request.head(11,0);
        Writer buffer=new Writer();buffer.map(Map.of("tReq",request.bytes.toByteArray()),0);
        Writer packet=new Writer();packet.number(3,1);packet.number(0,2);packet.number(0,3);packet.number(1,4);
        packet.string("liveui",5);packet.string("getCdnTokenInfoEx",6);packet.binary(buffer.bytes.toByteArray(),7);
        packet.number(5000,8);packet.map(Map.of(),9);packet.map(Map.of(),10);
        byte[] body=packet.bytes.toByteArray(),full=ByteBuffer.allocate(body.length+4).putInt(body.length+4).put(body).array();
        byte[] response=BroadcastHttp.binary("https://wup.huya.com/",full);
        if(response.length<4)throw new IOException("HUYA_TUP_EMPTY");
        Reader reader=new Reader(Arrays.copyOfRange(response,4,response.length));
        Map<Integer,Object> values=reader.fields(false);
        Object encoded=values.get(7);
        if(!(encoded instanceof byte[]))throw new IOException("HUYA_TUP_BUFFER");
        Object mapping=new Reader((byte[])encoded).fields(false).get(0);
        if(!(mapping instanceof Map))throw new IOException("HUYA_TUP_MAP");
        Object entry=((Map<?,?>)mapping).get("tRsp");
        if(!(entry instanceof byte[]))throw new IOException("HUYA_TUP_REPLY");
        Object struct=new Reader((byte[])entry).fields(false).get(0);
        if(!(struct instanceof Map))throw new IOException("HUYA_TUP_STRUCT");
        Object token=((Map<?,?>)struct).get(0);
        if(!(token instanceof String)||!((String)token).contains("wsTime"))throw new IOException("HUYA_TUP_TOKEN");
        return (String)token;
    }
    private static final class Reader{
        final ByteBuffer b;
        Reader(byte[] value){b=ByteBuffer.wrap(value);}
        int head(){int h=b.get()&255;if(h>>>4==15)h=((b.get()&255)<<4)|(h&15);return h;}
        Map<Integer,Object> fields(boolean nested)throws IOException{
            Map<Integer,Object> out=new HashMap<>();
            while(b.hasRemaining()){int h=head();if((h&15)==11){if(nested)return out;throw new IOException("TARS_END");}out.put(h>>>4,value(h&15));}
            if(nested)throw new IOException("TARS_TRUNCATED");
            return out;
        }
        int size()throws IOException{
            Object count=value(head()&15);
            if(!(count instanceof Number))throw new IOException("TARS_SIZE");
            int n=((Number)count).intValue();
            if(n<0||n>1024*1024)throw new IOException("TARS_SIZE");
            return n;
        }
        byte[] bytes(int length)throws IOException{if(length<0||length>b.remaining())throw new IOException("TARS_LENGTH");byte[] v=new byte[length];b.get(v);return v;}
        Object value(int type)throws IOException{
            return switch(type){
                case 0->b.get();case 1->b.getShort();case 2->b.getInt();case 3->b.getLong();
                case 4->b.getFloat();case 5->b.getDouble();
                case 6->new String(bytes(b.get()&255),StandardCharsets.UTF_8);
                case 7->new String(bytes(b.getInt()),StandardCharsets.UTF_8);
                case 8->{int count=size();Map<Object,Object> map=new LinkedHashMap<>();for(int i=0;i<count;i++){Object key=value(head()&15);map.put(key,value(head()&15));}yield map;}
                case 9->{int count=size();List<Object> list=new ArrayList<>();for(int i=0;i<count;i++)list.add(value(head()&15));yield list;}
                case 10->fields(true);case 12->0;
                case 13->{if((head()&15)!=0)throw new IOException("TARS_BYTES");yield bytes(size());}
                default->throw new IOException("TARS_TYPE_"+type);
            };
        }
    }
}
