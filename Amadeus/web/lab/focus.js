import * as T from './three.min.js';

// Soften just the room on the short call lens. The colour pass leaves the
// scene's depth buffer intact so even transparent edges respect furniture.
export function callFocus(renderer) {
  const uniforms={backdrop:{value:null}, stepUV:{value:new T.Vector2()}, strength:{value:0}};
  const screen=new T.Mesh(new T.PlaneGeometry(2,2),new T.ShaderMaterial({
    uniforms,depthWrite:false,depthTest:false,
    vertexShader:`
      varying vec2 vUv;
      void main(){ vUv=uv; gl_Position=vec4(position.xy,0.,1.); }
    `,
    fragmentShader:`
      uniform sampler2D backdrop;
      uniform vec2 stepUV;
      uniform float strength;
      varying vec2 vUv;
      void main(){
        vec3 c=texture2D(backdrop,vUv).rgb*2.;
        for(int i=0;i<12;i++) {
          float a=float(i)*2.399963;
          vec2 offset=vec2(cos(a),sin(a))*sqrt(float(i)+1.);
          c+=texture2D(backdrop,vUv+stepUV*offset).rgb;
        }
        c/=14.;
        float vignette=dot(vUv-.5,vUv-.5);
        gl_FragColor=vec4(c*(1.-strength*(.045+.34*vignette)),1.);
      }
    `
  }));
  screen.frustumCulled=false;
  return {
    draw(camera,width,height,amount){
      if(amount<=.01)return;
      let buffer=uniforms.backdrop.value;
      if(!buffer || buffer.image.width!==width || buffer.image.height!==height){
        buffer?.dispose();
        buffer=new T.FramebufferTexture(width,height);
        buffer.minFilter=buffer.magFilter=T.LinearFilter;
        uniforms.backdrop.value=buffer;
      }
      uniforms.stepUV.value.set(height/width,1).multiplyScalar(.00108*amount);
      uniforms.strength.value=amount;
      renderer.copyFramebufferToTexture(buffer);
      renderer.render(screen,camera);
    },
    dispose(){
      uniforms.backdrop.value?.dispose();
      screen.geometry.dispose();
      screen.material.dispose();
    }
  };
}
