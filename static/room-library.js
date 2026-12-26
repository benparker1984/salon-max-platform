(() => {
 const entries=JSON.parse(document.getElementById('room-library-data')?.textContent||'[]');
 const catalogue=typeof sunbedCatalogueByManufacturer==='undefined'?{}:sunbedCatalogueByManufacturer;
 for (const entry of entries) {
   const models=catalogue[entry.manufacturer] ||= [];
   if(!models.some(row=>row.model===entry.model))models.push({model:entry.model});
 }
 function update(form) {
   const manufacturer=form.querySelector('.sunbed-manufacturer').value;
   const model=form.querySelector('.sunbed-model').value;
   const select=form.querySelector('.room-image-choice');if(!select)return;
   let matches=0;
   for(const option of select.options) {
     if(!option.dataset.manufacturer)continue;
     const match=(!manufacturer||manufacturer===option.dataset.manufacturer)&&(!model||model===option.dataset.model);
     option.hidden=!match;option.disabled=!match;if(match)matches++;
     if(!match&&option.selected)select.value='keep';
   }
   const hint=form.querySelector('.room-image-hint');hint.textContent=matches?`${matches} picture(s) available for this selection.`:'No matching pictures yet. Upload a photo to start this model’s collection.';
   const image=form.querySelector('.room-image-preview');const src=select.selectedOptions[0]?.dataset.preview;
   image.hidden=!src;if(src)image.src=src;
 }
 document.querySelectorAll('.sunbed-manufacturer').forEach(select=>{
   for(const manufacturer of Object.keys(catalogue))if(!Array.from(select.options).some(option=>option.value===manufacturer))select.add(new Option(manufacturer,manufacturer));
   if(select.dataset.selectedManufacturer)select.value=select.dataset.selectedManufacturer;
   const form=select.closest('form');const model=form.querySelector('.sunbed-model');
   const previous=model.dataset.selectedModel||model.value;
   populateSunbedModelSelect(model);if(previous)model.value=previous;
   select.addEventListener('change',()=>update(form));model.addEventListener('change',()=>update(form));
   form.querySelector('.room-image-choice')?.addEventListener('change',event=>{
     const option=event.target.selectedOptions[0];const choice=event.target.value;
     if(option.dataset.manufacturer&&(!select.value||!model.value)){
       select.value=option.dataset.manufacturer;model.dataset.selectedModel=option.dataset.model;
       populateSunbedModelSelect(model);model.value=option.dataset.model;event.target.value=choice;
     }update(form);
   });
   const share=form.querySelector('.share-room-photo');const rights=form.querySelector('.room-photo-rights');
   share?.addEventListener('change',()=>{rights.required=share.checked;});
   form.addEventListener('submit',event=>{
     if(share.checked&&!form.querySelector('input[type=file]').files.length){event.preventDefault();share.setCustomValidity('Choose a photo to contribute, or untick sharing.');share.reportValidity();}
   });share?.addEventListener('change',()=>share.setCustomValidity(''));
   form.querySelector('input[type=file]')?.addEventListener('change',()=>share.setCustomValidity(''));
   update(form);
 });
})();
