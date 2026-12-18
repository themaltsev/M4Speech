// GJS/Cairo port of the Windows orb: five projected glass membranes and two noise fibers.
import Cairo from 'cairo';
const TAU=Math.PI*2;
const clamp=(x,a=0,b=1)=>Math.min(b,Math.max(a,x));
const mix=(a,b,t)=>a.map((v,i)=>v+(b[i]-v)*t);
const rgb=h=>/^#[0-9a-f]{6}$/i.test(h)?[1,3,5].map(i=>parseInt(h.slice(i,i+2),16)/255):[.196,.722,.78];
const variations=[[4,10,12,.76],[-12,-12,-15,.65],[12,15,5,.72],[-8,8,-10,.8],[8,-5,15,.64]];
const grad=[[1,1,0],[-1,1,0],[1,-1,0],[-1,-1,0],[1,0,1],[-1,0,1],[1,0,-1],[-1,0,-1],[0,1,1],[0,-1,1],[0,1,-1],[0,-1,-1]];
function permutation(seed){
    const p=Array.from({length:256},(_,i)=>i);
    for(let i=255;i>0;i--){seed=(Math.imul(seed,1664525)+1013904223)>>>0;const j=seed%(i+1);[p[i],p[j]]=[p[j],p[i]];}
    return p.concat(p);
}
const perms=[permutation(101),permutation(162),permutation(507)];
function noise(x,y,z,p){
    const skew=(x+y+z)/3,i=Math.floor(x+skew),j=Math.floor(y+skew),k=Math.floor(z+skew),u=(i+j+k)/6;
    x=x-i+u;y=y-j+u;z=z-k+u;
    const rank=[0,1,2].sort((a,b)=>[x,y,z][b]-[x,y,z][a]);
    let sum=0;
    for(let step=0;step<4;step++){
        const d=[0,1,2].map(a=>Number(rank.indexOf(a)<step));
        const a=x-d[0]+step/6,b=y-d[1]+step/6,c=z-d[2]+step/6,w=.6-a*a-b*b-c*c;
        if(w>0){const g=grad[p[((i+d[0])&255)+p[((j+d[1])&255)+p[(k+d[2])&255]]]%12];sum+=w**4*(g[0]*a+g[1]*b+g[2]*c);}
    }
    return 32*sum;
}
function shade(color,index){
    const [r,g,b]=color,hi=Math.max(r,g,b),lo=Math.min(r,g,b),d=hi-lo;
    let l=(hi+lo)/2,s=d?d/(1-Math.abs(2*l-1)):0,h=0;
    if(d)h=(hi===r?(g-b)/d:hi===g?(b-r)/d+2:(r-g)/d+4)/6;
    const [dh,ds,dl]=variations[index];h=((h+dh/360)%1+1)%1;l=clamp(l+(dl+4)/100,.20,.78);s=clamp(s+ds/100,.35,1);
    const a=s*Math.min(l,1-l);return [0,8,4].map(n=>{const k=(n+h*12)%12;return l-a*Math.max(-1,Math.min(k-3,9-k,1));});
}
function source(cr,c,a=1){cr.setSourceRGBA(...c,a);}
function radial(cr,x,y,r,stops){const p=new Cairo.RadialGradient(x,y,0,x,y,r);for(const [t,c,a] of stops)p.addColorStopRGBA(t,...c,a);cr.setSource(p);}
function circle(cr,x,y,r){cr.newPath();cr.arc(x,y,r,0,TAU);}
function polygon(cr,points){cr.moveTo(...points[0]);for(let i=1;i<points.length;i++)cr.lineTo(...points[i]);cr.closePath();}
function membrane(cr,color,index,angle,time){
    const phase=index*1.37,turn=angle*Math.PI/180;
    const tilt=[.25,.9,1.9,2.6,.55][index]+Math.sin(time*.43+phase)*.22,sway=[-.5,.65,-.85,.3,.9][index]+Math.sin(time*.31+phase)*.2;
    const roll=[-.65,.8,-.3,1.2,-1.05][index]+Math.sin(time*.23+phase)*.12,curve=[.35,.8,1.1,.55,.95][index]+Math.sin(time*(.38+index*.06)+phase)*.22;
    const radius=12.5+index*.35,ct=Math.cos(turn),st=Math.sin(turn),ci=Math.cos(tilt),si=Math.sin(tilt),cs=Math.cos(sway),ss=Math.sin(sway),co=Math.cos(roll),so=Math.sin(roll);
    const project=(x,y)=>{const bent=Math.sin(curve*x)/curve,z=(1-Math.cos(curve*x))/curve-curve/6,rx=bent*ct-y*st,ry=bent*st+y*ct,ty=ry*ci-z*si,tz=ry*si+z*ci,tx=rx*cs+tz*ss,depth=-rx*ss+tz*cs,p=radius/(1-depth*.18);return [(tx*co-ty*so)*p,(tx*so+ty*co)*p];};
    const rows=[];for(let j=0;j<=16;j++){const y=-1+j/8,half=Math.sqrt(Math.max(0,1-y*y));rows.push(Array.from({length:13},(_,k)=>project(half*(-1+k/6),y)));}
    const c=shade(color,index),opacity=variations[index][3];cr.save();cr.setOperator(Cairo.Operator.SCREEN);cr.newPath();
    for(let j=0;j<16;j++)polygon(cr,rows[j].concat([...rows[j+1]].reverse()));
    radial(cr,-5,-6,25,[[0,mix(c,[1,1,1],.18),.65*.25*opacity],[.34,c,.9*.25*opacity],[.75,c,.45*.25*opacity],[1,c,.08*.25*opacity]]);cr.fill();
    cr.newPath();polygon(cr,Array.from({length:96},(_,k)=>project(Math.cos(k*TAU/96),Math.sin(k*TAU/96))));source(cr,c,.18*opacity);cr.setLineWidth(.3);cr.stroke();cr.restore();
}
function fibers(time,drive){
    return [0,1].map(index=>{
        const phase=[1.3,3.7][index],clock=time*(.19+index*.025)+phase,radius=18.1-index*1.55,spatial=.65+index*.38,intensity=(.12+drive*2.1)*(1+index*.08),p=perms[index];
        return Array.from({length:64},(_,i)=>{
            const a=i*TAU/64,co=Math.cos(a),si=Math.sin(a),dis=c=>noise(co*spatial+c,si*spatial,clock,p)*.88+noise(co*1.8+c,si*1.8,clock*.8+13.7,p)*.12;
            const x=co*radius+dis(0)*intensity,y=si*radius*(.84+index*.05)+dis(17.3)*intensity,z=Math.sin(a+clock*.4+phase)*4+dis(39.1)*intensity*1.5;
            return {x,y,z,co,si,width:(.105-index*.015)*(1+.65*noise(co+61,si,clock*.6,p)),perspective:1/(1-z/65)};
        });
    });
}
function drawFibers(cr,color,vertices,front){
    const point=(v,side)=>[(v.x+side*v.co*v.width)*v.perspective,(v.y+side*v.si*v.width)*v.perspective];
    for(const ring of vertices)for(let i=0;i<ring.length;i++){const a=ring[i],b=ring[(i+1)%ring.length];if((a.z+b.z>=0)!==front)continue;cr.newPath();polygon(cr,[point(a,1),point(b,1),point(b,-1),point(a,-1)]);source(cr,mix(color,[1,1,1],.30),front ? .42 : .12);cr.fill();}
}
export class Ease{
    constructor(){this.from=0;this.target=0;this.at=0;this.duration=0;}
    value(now){if(!this.duration)return this.target;const t=clamp((now-this.at)/this.duration);return this.from+(this.target-this.from)*t*t*(3-2*t);}
    update(target,now,ms){const current=this.value(now),duration=Math.max(0,ms/1000);if(!duration){this.from=this.target=target;this.duration=0;return target;}if(target!==this.target||(this.duration!==duration&&current!==this.target)){this.from=current;this.target=target;this.at=now;this.duration=duration;}return this.value(now);}
}
export class OrbMotion{
    constructor(){this.active=new Ease();this.timer=new Ease();this.level=0;this.scale=0;this.time=0;this.surface=0;this.angles=[31,123,236,308,98];this.angularSpeed=16;this.last=null;this.label=0;this.previous=null;this.tickAt=0;this.lastSystemAudioAt=-10;}
    step(state,now){
        const dt=this.last===null?0:clamp(now-this.last,0,.25);this.last=now;
        const playing=state.mode==='playing',preparing=state.mode==='preparing';
        if(state.system_audio===true&&state.level>.025)this.lastSystemAudioAt=now;
        const reactive=playing||(state.system_audio===true&&now-this.lastSystemAudioAt<.3);
        const target=reactive?clamp(state.level||0):0;
        const a=this.active.update(Number(reactive),now,state.transition_ms),timer=this.timer.update(Number(preparing),now,state.timer_transition_ms);
        if(preparing&&state.elapsed!==this.label){this.previous=this.tickAt?this.label:null;this.label=state.elapsed;this.tickAt=now;}
        if(!preparing&&timer===0){this.previous=null;this.tickAt=0;}
        const tick=this.previous===null||!state.timer_tick_ms?1:clamp((now-this.tickAt)*1000/state.timer_tick_ms);
        this.level+=(target-this.level)*(1-Math.exp(-dt/(target>this.level ? .065 : .7)));
        this.scale+=(target-this.scale)*(1-Math.exp(-dt/(target>this.scale ? .065 : reactive ? .19 : Math.max(.065,state.transition_ms/3000))));
        const speed=(state.idle_speed+(state.speech_speed-state.idle_speed)*a)/100,drive=clamp(this.level)**.8*state.intensity/100;
        this.time+=dt*(.24+(.76+drive*.65)*a)*speed;const delta=dt*speed;this.surface+=delta;
        const angular=16+target**1.15*190/1.4*state.intensity/100;
        this.angularSpeed+=(angular-this.angularSpeed)*(1-Math.exp(-dt*(angular>this.angularSpeed?1.4:.45)));
        [.97,1.03,1.01,.99,1.02].forEach((f,i)=>this.angles[i]+=this.angularSpeed*f*(1+.04*noise(this.surface*(.08+i*.004),17.3+i*11,39.1+i*7,perms[2]))*delta);
        return {active:a,timer,label:this.label,previous:this.previous,tick,drive:drive*a,scale:1+(state.peak_scale/100-1)*clamp(this.scale*a)**.8,time:this.time,surface:this.surface,angles:this.angles};
    }
}
export function paintOrb(cr,width,height,state,motion){
    const diameter=Math.min(state.idle_size*motion.scale,Math.max(1,height-4),Math.max(1,width-4));
    const color=mix(rgb(state.idle_color),rgb(state.active_color),motion.active);
    cr.save();cr.translate(width/2,height/2);cr.scale(diameter/36,diameter/36);
    circle(cr,0,0,21);radial(cr,0,0,21,[[0,color,.12],[.75,color,.08],[1,color,0]]);cr.fill();
    circle(cr,0,0,18);cr.save();cr.clip();cr.scale(1,30/27);
    radial(cr,-1.8,-3.24,27,[[0,mix([15/255,23/255,33/255],color,.30/.972),.972],[.74,color,.04],[1,color,.04]]);cr.paint();
    radial(cr,-8.1,-7.58,23,[[0,color,.12],[.4,color,0],[1,color,0]]);cr.paint();cr.restore();
    const rings=fibers(motion.time,motion.drive);drawFibers(cr,color,rings,false);
    for(let i=0;i<5;i++)membrane(cr,color,i,motion.angles[i],motion.surface);
    const breath=Math.sin(motion.surface*Math.PI/1.8);circle(cr,-2+breath,-1.5,4);radial(cr,-2+breath,-1.5,4,[[0,mix(color,[1,1,1],.3),.32],[1,color,0]]);cr.fill();
    drawFibers(cr,color,rings,true);cr.restore();
    if(motion.timer>0){
        const mode=state.timer_animation||'fade',tickMode=state.timer_tick_animation||'slide',strength=clamp((state.timer_animation_strength??65)/100);
        const draw=(label,opacity,style,progress,outgoing=false)=>{
            if(opacity<=0)return;
            label=String(Math.max(0,label||0));cr.save();
            cr.selectFontFace('Sans',Cairo.FontSlant.NORMAL,Cairo.FontWeight.BOLD);
            cr.setFontSize(Math.min(state.timer_size,height-4)*Math.min(1,2/label.length));
            const e=cr.textExtents(label);
            let scale=1,offset=0;
            if(style==='zoom')scale=1+(outgoing?1:-1)*.5*strength*(1-progress);
            if(style==='pulse')scale=1+(outgoing?-1:1)*.23*strength*(1-progress);
            if(style==='slide')offset=(outgoing?-1:1)*height*.23*strength*(1-progress);
            cr.translate(width/2,height/2+offset);cr.scale(scale,scale);
            source(cr,rgb(state.timer_color),opacity);
            cr.moveTo(-e.width/2-e.xBearing,-e.height/2-e.yBearing);cr.showText(label);cr.restore();
        };
        const outer=mode==='none'?1:motion.timer,tick=motion.tick;
        if(motion.previous!==null&&tick<1&&tickMode!=='none'){
            draw(motion.previous,outer*(1-tick),tickMode,1-tick,true);
            draw(motion.label,outer*tick,tickMode,tick);
        }else{
            const progress=motion.timer;
            draw(motion.label,outer,mode,progress);
        }
    }
}
