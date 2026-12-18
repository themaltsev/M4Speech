import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {OrbMotion,paintOrb} from './orb.js';
const now=()=>GLib.get_monotonic_time()/1e6;
const file=name=>Gio.File.new_for_path(GLib.build_filenamev([GLib.get_user_runtime_dir(),'m4speech-orb',name]));
const decoder=new TextDecoder(),encoder=new TextEncoder();
const bounded=(v,d,min,max)=>Number.isFinite(Number(v))?Math.max(min,Math.min(max,Number(v))):d;
function normalize(s){
    const color=(key,fallback)=>/^#[0-9a-f]{6}$/i.test(s[key]||'')?s[key]:fallback;
    return {mode:['idle','preparing','playing'].includes(s.mode)?s.mode:'idle',elapsed:bounded(s.elapsed,0,0,86400),level:bounded(s.level,0,0,1),
        system_audio:s.system_audio===true,
        idle_size:bounded(s.idle_size,25,16,40),peak_scale:bounded(s.peak_scale,150,100,200),intensity:bounded(s.intensity,100,0,200),
        idle_speed:bounded(s.idle_speed,100,0,250),speech_speed:bounded(s.speech_speed,100,0,250),timer_size:bounded(s.timer_size,14,8,28),
        transition_ms:bounded(s.transition_ms,350,0,1500),timer_transition_ms:bounded(s.timer_transition_ms,350,0,1500),
        timer_animation:['fade','zoom','slide','pulse','none'].includes(s.timer_animation)?s.timer_animation:'fade',
        timer_animation_strength:bounded(s.timer_animation_strength,65,0,100),
        timer_tick_animation:['fade','zoom','slide','pulse','none'].includes(s.timer_tick_animation)?s.timer_tick_animation:'slide',
        timer_tick_ms:bounded(s.timer_tick_ms,350,0,900),
        idle_color:color('idle_color','#32B8C7'),active_color:color('active_color','#25C98A'),timer_color:color('timer_color','#FFFFFF')};
}
export default class M4SpeechExtension extends Extension{
    enable(){
        this._enabled=true;this._failed=false;this._state=null;this._lastState=0;this._reading=false;this._motion=new OrbMotion();this._heartbeatAt=0;this._fpsAt=now();this._fpsFrames=0;this._fps=0;this._cancel=new Gio.Cancellable();
        this._button=new PanelMenu.Button(0,'M4Speech',false);
        this._area=new St.DrawingArea({style_class:'m4speech-native-orb',width:34,height:Math.max(12,Main.panel.height-4),y_expand:true,y_align:Clutter.ActorAlign.CENTER});
        this._button.add_child(this._area);
        this._button.menu.addAction('Настройки',()=>this._command('settings'));
        this._button.menu.addAction('Остановить озвучивание',()=>this._command('stop'));
        this._button.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._button.menu.addAction('Выход',()=>this._command('quit'));
        this._area.connect('repaint',area=>{
            const cr=area.get_context();
            try{if(this._state){const [w,h]=area.get_surface_size();if(w>0&&h>0){paintOrb(cr,w,h,this._state,this._motion.step(this._state,now()));this._painted=true;const t=now();this._fpsFrames++;const dt=t-this._fpsAt;if(dt>=1){this._fps=this._fpsFrames/dt;this._fpsFrames=0;this._fpsAt=t;}}}}
            catch(e){this._painted=false;this._failed=true;console.error(e);}finally{cr.$dispose();}
        });
        Main.panel.addToStatusArea('m4speech-native-orb',this._button,0,'right');this._button.hide();
        this._timeline=new Clutter.Timeline({actor:this._area,duration:1000,repeat_count:-1});
        this._timeline.connect('new-frame',()=>{if(this._button?.visible&&this._state)this._area.queue_repaint();});
        this._poll=GLib.timeout_add(GLib.PRIORITY_DEFAULT,40,()=>{if(this._failed){if(this._button?.visible)this._hide();return GLib.SOURCE_CONTINUE;}this._read();if(this._button?.visible&&now()-this._lastState>1.5)this._hide();return GLib.SOURCE_CONTINUE;});
        this._read();
    }
    _read(){
        if(this._reading||!this._enabled||this._failed)return;this._reading=true;const cancellable=this._cancel;
        file('state.json').load_contents_async(cancellable,(source,result)=>{
            if(cancellable!==this._cancel||!this._enabled)return;this._reading=false;
            try{
                const [ok,bytes]=source.load_contents_finish(result);if(!ok||bytes.length>8192)return;
                const s=JSON.parse(decoder.decode(bytes));if(s.protocol!==1||!Number.isFinite(s.at)||Math.abs(now()-s.at)>1.5)return;
                this._state=normalize(s);this._lastState=now();
                const width=Math.max(24,Math.min(84,Math.ceil(this._state.idle_size*this._state.peak_scale/100+4)));
                const height=Math.max(12,Main.panel.height-4);
                if(this._area.width!==width||this._area.height!==height)this._area.set_size(width,height);
                if(!this._button.visible){this._painted=false;this._button.show();this._timeline.start();this._area.queue_repaint();}
                if(this._painted&&now()-this._heartbeatAt>.5)this._writeHeartbeat();
            }catch(error){if(!error.matches?.(Gio.IOErrorEnum,Gio.IOErrorEnum.NOT_FOUND)&&!error.matches?.(Gio.IOErrorEnum,Gio.IOErrorEnum.CANCELLED)&&!this._readErrorLogged){this._readErrorLogged=true;console.error('M4Speech native orb state:',error);}}
        });
    }
    _writeHeartbeat(){
        const at=now();let refresh_hz=null;
        try{const monitor=Main.layoutManager.primaryMonitor;const rate=global.display.get_monitor_refresh_rate(monitor.index);if(Number.isFinite(rate)&&rate>0)refresh_hz=rate;}catch(_error){}
        const metadata=this.metadata||{};
        const payload={at,fps:this._fps,refresh_hz,renderer:'gnome-native',extension_version:metadata['version-name']||String(metadata.version||'unknown')};
        try{file('extension-heartbeat').replace_contents(encoder.encode(JSON.stringify(payload)),null,false,Gio.FileCreateFlags.PRIVATE,null);this._heartbeatAt=at;}catch(error){if(!this._heartbeatErrorLogged){this._heartbeatErrorLogged=true;console.error('M4Speech native orb heartbeat:',error);}}
    }
    _command(command){try{file('command').replace_contents(encoder.encode(command),null,false,Gio.FileCreateFlags.PRIVATE,null);}catch(e){console.error(e);}}
    _hide(){this._timeline.stop();this._button.hide();this._state=null;this._motion=new OrbMotion();this._painted=false;try{file('extension-heartbeat').delete(null);}catch(_error){}}
    disable(){this._enabled=false;this._cancel?.cancel();this._cancel=null;if(this._poll){GLib.source_remove(this._poll);this._poll=0;}this._timeline?.stop();this._timeline=null;this._button?.destroy();this._button=null;this._area=null;this._state=null;try{file('extension-heartbeat').delete(null);}catch(_error){}}
}
