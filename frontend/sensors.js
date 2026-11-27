// Local face/iris feature extraction. No frame is sent to the conversation provider.
export async function observeFace(video, stream, onFrame, status, signal) {
  let detector, raf, stopped=false, lastFrame=-1, lastRun=0;
  const stop=()=>{stopped=true;cancelAnimationFrame(raf);detector?.close();detector=null;};
  signal.addEventListener('abort',stop,{once:true});
  const check=()=>{if(signal.aborted){stop();throw new DOMException('Cancelled','AbortError');}};
  try {
    check();video.srcObject=stream;await video.play();check();
    status('下载本地眼部与表情检测组件…');
    const {FaceLandmarker,FilesetResolver}=await import('https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.21/vision_bundle.mjs');check();
    const files=await FilesetResolver.forVisionTasks('https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.21/wasm');check();
    detector=await FaceLandmarker.createFromOptions(files,{baseOptions:{modelAssetPath:'https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task'},runningMode:'VIDEO',numFaces:1,outputFaceBlendshapes:true});check();
    status('眼部与表情通道已连接，正在建立双眼可见性。');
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
            onFrame({eyes,features:l&&r?[1,...l,...r]:null,brow:score('browInnerUp'),mouth:score('jawOpen'),now});
          }
        }
        raf=requestAnimationFrame(tick);
      }catch{stop();onFrame({eyes:'lost',features:null,now});status('检测中断，眼部与表情选择已暂停。');}
    }
    raf=requestAnimationFrame(tick);return stop;
  }catch(error){stop();throw error;}
}
