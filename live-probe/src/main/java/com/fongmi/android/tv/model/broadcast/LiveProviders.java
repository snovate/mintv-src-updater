package com.fongmi.android.tv.model.broadcast;

import java.util.List;

/** Single inventory used by live routing and the 34-platform acceptance matrix. */
final class LiveProviders {
    private LiveProviders() {}
    static List<RoomProvider> create() {
        return List.of(new HuyaProvider(),new DouyuProvider(),new BilibiliProvider(),new DouyinProvider(),
                new ShowroomProvider(),new ChzzkProvider(),new InkeProvider(),new MissevanProvider(),
                new AcfunProvider(),new PicartoProvider(),new CcProvider(),new TwitcastingProvider(),
                new SteamBroadcastProvider(),new KuaishouProvider(),new SeventeenLiveProvider(),
                new JdLiveProvider(),new KilaKilaProvider(),new SixRoomProvider(),new YyProvider(),new WeiboProvider(),
                new XiaohongshuProvider(),new KugouLiveProvider(),new BaiduLiveProvider(),new LookLiveProvider(),
                new TwitchProvider(),new SoopProvider(),new YouTubeProvider(),new TikTokProvider(),new KickProvider(),
                new BigoProvider(),new LiveMeProvider(),new NiconicoProvider(),new Fc2LiveProvider(),new PandaLiveProvider());
    }
}
