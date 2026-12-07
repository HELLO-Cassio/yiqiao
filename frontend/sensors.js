// Local face/iris feature extraction. No frame is sent to the conversation provider.
// v2: adds Mingmou ONNX gaze estimation (dual input: 36x60 gray eye patch + head pose).
// Feature vector becomes [1, lx, ly, rx, ry, gx, gy] when the gaze model is ready;
// falls back to the original 5-dim iris-offset vector otherwise, so calibration,
// ridge mapping and dwell selection in app.js/core.mjs keep working unchanged.
export async function observeFace(video, stream, onFrame, status, signal) {
  let detector, raf, stopped=false, lastFrame=-1, lastRun=0;
  let ortSession=null, ortLoading=false;
  let gazeInFlight=false, latestGaze=null, gazeMisses=0, gazeErrShown=false;
  let patchCanvas={v:null};
  const stop=()=>{stopped=true;cancelAnimationFrame(raf);detector?.close();detector=null;sharedDetector=null;};
  signal.addEventListener('abort',stop,{once:true});
  const check=()=>{if(signal.aborted){stop();throw new DOMException('Cancelled','AbortError');}};
  try {
    check();video.srcObject=stream;await video.play();check();
    if(sharedDetector){detector=sharedDetector;status('眼部与表情通道已连接，正在建立双眼可见性。');}
    else{
      status('下载本地眼部与表情检测组件…');
      const {FaceLandmarker,FilesetResolver}=await import('/vendor/mediapipe/vision_bundle.mjs');check();
      const files=await FilesetResolver.forVisionTasks('/vendor/mediapipe/wasm');check();
      detector=await FaceLandmarker.createFromOptions(files,{baseOptions:{modelAssetPath:'/vendor/facemodel/face_landmarker.task'},runningMode:'VIDEO',numFaces:1,outputFaceBlendshapes:true,outputFacialTransformationMatrixes:true});check();
      sharedDetector=detector;
    }
    status('眼部与表情通道已连接，正在建立双眼可见性。');
    // Gaze model: background load; legacy channels start immediately regardless.
    loadGazeModel(message=>{if(!stopped)status(message);}).then(s=>{ortSession=s;if(s)status('视线估计模型已连接：校准后可提升注视精度。');}).catch(()=>{});
    function tick(now){
      if(stopped)return;
      try{
        if(now-lastRun>65&&video.readyState>=2&&lastFrame!==video.currentTime){
          lastRun=now;lastFrame=video.currentTime;
          const result=detector.detectForVideo(video,now), face=result.faceLandmarks?.[0], shapes=result.faceBlendshapes?.[0]?.categories;
          if(!face||!shapes){onFrame({eyes:'lost',features:null,now});}
          else{
            const score=name=>shapes.find(c=>c.categoryName===name)?.score??0;
            const left=score('eyeBlinkLeft'),right=score('eyeBlinkRight');
            const eyes=Math.min(left,right)>.72?'closed':Math.max(left,right)<.3?'open':'uncertain';
            const normalized=(iris,a,b)=>{const width=Math.hypot(face[a].x-face[b].x,face[a].y-face[b].y);return width>.002?[(face[iris].x-(face[a].x+face[b].x)/2)/width,(face[iris].y-(face[a].y+face[b].y)/2)/width]:null;};
            const l=face.length>=478?normalized(468,33,133):null,r=face.length>=478?normalized(473,362,263):null;
            let features=l&&r?[1,...l,...r]:null;
            // Gaze channel: kick an async inference when idle; use the most recent result.
            if(ortSession&&l&&r&&eyes==='open'&&!gazeInFlight){
              gazeInFlight=true;
              const matrix=result.facialTransformationMatrixes?.[0]||null;
              inferGaze(video,patchCanvas,ortSession,face,matrix)
                .then(g=>{if(g){latestGaze=g;gazeMisses=0;}else if(++gazeMisses>30)latestGaze=null;})
                .catch(()=>{if(!gazeErrShown){gazeErrShown=true;status('视线推理异常，已自动降级为基础眼部通道。');}})
                .finally(()=>{gazeInFlight=false;});
            }
            if(features&&latestGaze)features=[...features,...latestGaze];
            onFrame({eyes,features,brow:score('browInnerUp'),mouth:score('jawOpen'),now});
          }
        }
        raf=requestAnimationFrame(tick);
      }catch{stop();onFrame({eyes:'lost',features:null,now});status('检测中断，眼部与表情选择已暂停。');}
    }
    raf=requestAnimationFrame(tick);return stop;
  }catch(error){stop();throw error;}
}

// ---- Mingmou gaze model support ----
const GAZE_MODEL_URL='/models/mingmou_gaze.onnx';
let ortLib=null; // onnxruntime-web module, kept at module scope for inferGaze
let sharedDetector=null; // FaceLandmarker is expensive to build; reuse across camera sessions
let sharedOrt=null;      // shared gaze ONNX session (memoized promise)

async function loadGazeModel(status){
  if(sharedOrt)return sharedOrt;
  sharedOrt=(async()=>{
    ortLib=await import('/vendor/ort/ort.min.mjs?v=2');
    ortLib.env.wasm.wasmPaths={mjs:'/vendor/ort/ort-wasm-simd-threaded.mjs?v=2',wasm:'/vendor/ort/ort-wasm-simd-threaded.wasm?v=2'}; // exact versioned URLs defeat stale cached 404s
    ortLib.env.wasm.numThreads=1; // single-threaded: the local dev server sends no COOP/COEP headers
    const session=await ortLib.InferenceSession.create(GAZE_MODEL_URL,{executionProviders:['wasm']});
    status('视线模型加载完成，校准后可提升注视精度。');
    return session;
  })();
  try{
    return await sharedOrt;
  }catch{
    sharedOrt=null; // allow retry on next camera start
    status('视线模型未加载，使用基础眼部通道。');
    return null;
  }
}

// Crop a 60x36 grayscale eye patch via an affine transform anchored on the eye corners,
// run the dual-input ONNX model (eye_image [1,1,36,60] + head_pose [1,2]),
// resolve to [gx, gy] gaze direction in radians, or null on any failure.
async function inferGaze(video, canvasRef, session, face, matrix){
  try{
    let canvas=canvasRef.v;
    if(!canvas){canvas=document.createElement('canvas');canvas.width=60;canvas.height=36;canvasRef.v=canvas;}
    const W=video.videoWidth,H=video.videoHeight;if(!W||!H)return null;
    const ctx=canvas.getContext('2d',{willReadFrequently:true});
    const o=face[33],i=face[133]; // right eye of the person (image-left); same convention as ptgaze
    if(!o||!i)return null;
    const Ox=o.x*W,Oy=o.y*H,Ix=i.x*W,Iy=i.y*H;
    const len=Math.hypot(Ix-Ox,Iy-Oy);if(len<1)return null;
    const ux=(Ix-Ox)/len,uy=(Iy-Oy)/len,vx=-uy,vy=ux; // u: outer->inner, v: perpendicular
    const Cx=(Ox+Ix)/2,Cy=(Oy+Iy)/2;
    const s=24/len; // eye region spans 2.5 corner-distances -> 60px patch width
    const a=s*ux,b=s*uy,c=s*vx,d=s*vy;
    const e=30-a*Cx-c*Cy,f=18-b*Cx-d*Cy;
    ctx.setTransform(1,0,0,1,0,0);ctx.clearRect(0,0,60,36);
    ctx.save();ctx.setTransform(a,b,c,d,e,f);ctx.drawImage(video,0,0);ctx.restore();
    const px=ctx.getImageData(0,0,60,36).data;
    const gray=new Float32Array(36*60);
    for(let p=0,q=0;p<px.length;p+=4,q++)gray[q]=(px[p]*0.299+px[p+1]*0.587+px[p+2]*0.114)/255;
    // Head pose (pitch, yaw in radians) from the facial transformation matrix.
    let head=null;
    if(matrix&&matrix.data&&matrix.data.length>=16){
      const t=matrix.data; // column-major 4x4; indexing works for both number[] and Float32Array
      const R21=t[6],R22=t[10],R20=t[8];
      const pitch=Math.asin(Math.max(-1,Math.min(1,R21)));
      const yaw=Math.atan2(-R20,R22);
      if(Number.isFinite(pitch)&&Number.isFinite(yaw))head=[pitch,yaw];
    }
    if(!head)return null;
    const feeds={
      eye_image:new ortLib.Tensor('float32',gray,[1,1,36,60]),
      head_pose:new ortLib.Tensor('float32',Float32Array.from(head),[1,2]),
    };
    const out=await session.run(feeds);
    const vec=out[Object.keys(out)[0]].data;
    return Number.isFinite(vec[0])&&Number.isFinite(vec[1])?[vec[0],vec[1]]:null;
  }catch{return null;}
}
