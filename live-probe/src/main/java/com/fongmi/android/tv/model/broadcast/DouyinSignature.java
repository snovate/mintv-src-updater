package com.fongmi.android.tv.model.broadcast;

import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.*;

/**
 * Independent Java implementation of the a_bogus protocol described by the
 * GPL-3.0+ dart_simple_live reference; see THIRD_PARTY_NOTICES.md.
 */
final class DouyinSignature {
    private static final String UA64 = "ckdp1h4ZKsUB80/Mfvw36XIgR25+WQAlEi7NLboqYTOPuzmFjJnryx9HVGDaStCe";
    private static final String OUT64 = "Dkdpgh2ZmsQB80/MfvV36XI1R45-WUAlEixNLwoqYTOPuzKFjJnry79HbGcaStCe";
    private static final SecureRandom RANDOM = new SecureRandom();
    private DouyinSignature() {}
    static String sign(String query, String ua) {
        long start = System.currentTimeMillis();
        byte[] url = hash(hash((query + "cus").getBytes(StandardCharsets.UTF_8)));
        byte[] cus = hash(hash("cus".getBytes(StandardCharsets.UTF_8)));
        byte[] user = hash(base64(rc4(ua.getBytes(StandardCharsets.UTF_8),new byte[]{0,1,14}), UA64).getBytes(StandardCharsets.UTF_8));
        long end = System.currentTimeMillis();
        int[] b = new int[73]; b[18]=44; b[8]=3;
        for(int i=0;i<4;i++) { b[20+i]=(int)(start >>> ((3-i)*8))&255; b[44+i]=(int)(end >>> ((3-i)*8))&255; }
        b[24]=(int)(start>>>32)&255; b[25]=(int)(start>>>40)&255;
        b[31]=1; b[37]=14;
        b[38]=url[21]&255;b[39]=url[22]&255;b[40]=cus[21]&255;b[41]=cus[22]&255;
        b[42]=user[23]&255;b[43]=user[24]&255;
        b[48]=3;b[49]=(int)(end>>>32)&255;b[50]=(int)(end>>>40)&255;
        int page=6241,aid=6383;
        for(int i=0;i<4;i++){b[52+i]=page>>>((3-i)*8)&255;b[57+i]=aid>>>(i*8)&255;}
        byte[] env="1536|747|1536|834|0|30|0|0|1536|834|1536|864|1525|747|24|24|Win32".getBytes(StandardCharsets.UTF_8);
        b[65]=env.length&255;b[66]=env.length>>>8;
        int check=0;
        int[] xor={18,20,26,30,38,40,42,21,27,31,35,39,41,43,22,28,32,36,23,29,33,37,44,45,46,47,48,49,50,24,25,52,53,54,55,57,58,59,60,65,66,70,71};
        for(int index:xor) check^=b[index];
        int[] order={18,20,52,26,30,34,58,38,40,53,42,21,27,54,55,31,35,57,39,41,43,22,28,32,60,36,23,29,33,37,44,45,59,46,47,48,49,50,24,25,65,66,70,71};
        byte[] payload=new byte[order.length+env.length+1];
        for(int i=0;i<order.length;i++)payload[i]=(byte)b[order[i]];
        System.arraycopy(env,0,payload,order.length,env.length);payload[payload.length-1]=(byte)check;
        byte[] encrypted=rc4(payload,new byte[]{121}),out=new byte[12+encrypted.length];
        int[][] options={{3,45},{1,0},{1,5}};
        for(int i=0;i<3;i++) {
            int r=RANDOM.nextInt(10000),lo=r&255,hi=r>>>8;
            out[i*4]=(byte)((lo&170)|(options[i][0]&85));
            out[i*4+1]=(byte)((lo&85)|(options[i][0]&170));
            out[i*4+2]=(byte)((hi&170)|(options[i][1]&85));
            out[i*4+3]=(byte)((hi&85)|(options[i][1]&170));
        }
        System.arraycopy(encrypted,0,out,12,encrypted.length);
        return base64(out,OUT64)+"=";
    }
    static byte[] rc4(byte[] input,byte[] key) {
        int[] state=new int[256];for(int i=0;i<256;i++)state[i]=i;
        int j=0;for(int i=0;i<256;i++){j=(j+state[i]+(key[i%key.length]&255))&255;int t=state[i];state[i]=state[j];state[j]=t;}
        byte[] out=new byte[input.length];int i=0;j=0;
        for(int k=0;k<input.length;k++){i=(i+1)&255;j=(j+state[i])&255;int t=state[i];state[i]=state[j];state[j]=t;out[k]=(byte)(input[k]^state[(state[i]+state[j])&255]);}
        return out;
    }
    static String base64(byte[] input,String alphabet) {
        StringBuilder out=new StringBuilder();
        int total=(input.length*4+2)/3;
        for(int i=0;i<total;i++) {
            int bit=i*6,index=bit/8,shift=bit%8;
            int value=(input[index]&255)<<8;
            if(index+1<input.length)value|=input[index+1]&255;
            out.append(alphabet.charAt((value>>>(10-shift))&63));
        }
        return out.toString();
    }
    static byte[] hash(byte[] input) {
        int length=((input.length+9+63)/64)*64;
        byte[] data=Arrays.copyOf(input,length);data[input.length]=(byte)128;
        long bits=(long)input.length*8;for(int i=0;i<8;i++)data[length-1-i]=(byte)(bits>>>(i*8));
        int[] v={0x7380166f,0x4914b2b9,0x172442d7,0xda8a0600,0xa96f30bc,0x163138aa,0xe38dee4d,0xb0fb0e4e};
        for(int block=0;block<length;block+=64) {
            int[] w=new int[68];for(int i=0;i<16;i++){int p=block+i*4;w[i]=(data[p]&255)<<24|(data[p+1]&255)<<16|(data[p+2]&255)<<8|data[p+3]&255;}
            for(int i=16;i<68;i++){int x=w[i-16]^w[i-9]^Integer.rotateLeft(w[i-3],15);w[i]=x^Integer.rotateLeft(x,15)^Integer.rotateLeft(x,23)^Integer.rotateLeft(w[i-13],7)^w[i-6];}
            int a=v[0],b=v[1],c=v[2],d=v[3],e=v[4],f=v[5],g=v[6],h=v[7];
            for(int j=0;j<64;j++) {
                int s1=Integer.rotateLeft(Integer.rotateLeft(a,12)+e+Integer.rotateLeft(j<16?0x79cc4519:0x7a879d8a,j),7);
                int s2=s1^Integer.rotateLeft(a,12);
                int ff=j<16?a^b^c:(a&b)|(a&c)|(b&c),gg=j<16?e^f^g:(e&f)|(~e&g);
                int t1=ff+d+s2+(w[j]^w[j+4]),t2=gg+h+s1+w[j];
                d=c;c=Integer.rotateLeft(b,9);b=a;a=t1;h=g;g=Integer.rotateLeft(f,19);f=e;e=t2^Integer.rotateLeft(t2,9)^Integer.rotateLeft(t2,17);
            }
            int[] next={a,b,c,d,e,f,g,h};for(int i=0;i<8;i++)v[i]^=next[i];
        }
        byte[] out=new byte[32];for(int i=0;i<32;i++)out[i]=(byte)(v[i/4]>>>((3-i%4)*8));return out;
    }
}
